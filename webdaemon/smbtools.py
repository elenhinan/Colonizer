import json
import os
import re
import subprocess
from threading import Lock

SMB_HELPER_PATH = '/usr/local/sbin/colonizer-mount-smb'
ALLOWED_SMB_VERSIONS = ('3.0', '3.1.1', '2.1', 'auto')
SHARE_RE = re.compile(r'^//[^/\s\\]+/[^/\s\\][^\r\n]*$')

_mount_lock = Lock()


def normalize_smb_share(share: str) -> str:
	if not isinstance(share, str):
		return ''
	s = share.strip().replace('\\', '/')
	while s.endswith('/') and len(s) > 2:
		s = s[:-1]
	return s


def validate_smb_settings(raw: dict, existing_password: str = '', require_share: bool = False):
	"""Validate SMB mount settings.

	Returns (cleaned_dict, field_errors_dict).
	"""
	if not isinstance(raw, dict):
		return {}, {'share': 'Invalid SMB settings payload.'}

	errors = {}

	enabled_raw = raw.get('enabled', False)
	if isinstance(enabled_raw, bool):
		enabled = enabled_raw
	elif isinstance(enabled_raw, str):
		enabled = enabled_raw.strip().lower() in ('true', '1', 'yes', 'on')
	else:
		enabled = bool(enabled_raw)

	share = normalize_smb_share(raw.get('share', ''))
	if enabled or require_share:
		if not share:
			errors['share'] = 'Share path is required (e.g. //fileserver/share).'
		elif not SHARE_RE.match(share) or '/..' in share or '../' in share:
			errors['share'] = 'Share path must be in //server/share (or \\\\server\\share) format.'
	elif share:
		if not SHARE_RE.match(share) or '/..' in share or '../' in share:
			errors['share'] = 'Share path must be in //server/share (or \\\\server\\share) format.'

	mp_raw = str(raw.get('mountpoint', '/mnt/data') or '/mnt/data').strip()
	mountpoint = os.path.normpath(mp_raw)
	if not mountpoint.startswith('/mnt/') or mountpoint == '/mnt' or '..' in mountpoint.split('/'):
		errors['mountpoint'] = 'Mountpoint must be a subdirectory under /mnt/ (e.g. /mnt/data).'

	username = str(raw.get('username', '') or '').strip()
	if '\n' in username or '\r' in username or '\x00' in username:
		errors['username'] = 'Username contains invalid characters.'

	password_in = raw.get('password', '')
	if password_in is None:
		password_in = ''
	password_in = str(password_in)
	if '\n' in password_in or '\r' in password_in or '\x00' in password_in:
		errors['password'] = 'Password contains invalid characters.'
	password = password_in if password_in != '' else (existing_password or '')

	domain = str(raw.get('domain', '') or '').strip()
	if '\n' in domain or '\r' in domain or '\x00' in domain:
		errors['domain'] = 'Domain contains invalid characters.'

	version = str(raw.get('version', '3.0') or '3.0').strip()
	if version not in ALLOWED_SMB_VERSIONS:
		errors['version'] = f"Version must be one of: {', '.join(ALLOWED_SMB_VERSIONS)}."

	cleaned = {
		'enabled': enabled,
		'share': share,
		'mountpoint': mountpoint,
		'username': username,
		'password': password,
		'domain': domain,
		'version': version,
	}
	return cleaned, errors


def get_smb_mount_status(mountpoint: str = '/mnt/data', savepath: str = '') -> dict:
	"""Inspect /proc/mounts and mountpoint/savepath status."""
	mp = os.path.normpath(mountpoint or '/mnt/data')
	mounted = os.path.ismount(mp)
	source = None
	fstype = None

	try:
		with open('/proc/mounts', 'r', encoding='utf-8') as f:
			for line in f:
				parts = line.split()
				if len(parts) >= 3 and parts[1] == mp:
					source = parts[0].replace('\\040', ' ')
					fstype = parts[2]
	except OSError:
		pass

	writable = False
	if mounted:
		check_dir = savepath if (savepath and os.path.isdir(savepath)) else mp
		writable = os.access(check_dir, os.W_OK)

	return {
		'mounted': mounted,
		'mountpoint': mp,
		'source': source,
		'fstype': fstype,
		'writable': writable,
		'helper_available': os.path.isfile(SMB_HELPER_PATH),
	}


def _run_smb_helper(action: str, payload: dict, timeout: int = 15) -> dict:
	if not os.path.isfile(SMB_HELPER_PATH):
		return {
			'ok': False,
			'helper_available': False,
			'error': f'SMB mount helper ({SMB_HELPER_PATH}) is not installed.',
		}

	cmd = [SMB_HELPER_PATH, action]
	if os.geteuid() != 0:
		cmd = ['sudo', '-n'] + cmd

	try:
		res = subprocess.run(
			cmd,
			input=json.dumps(payload),
			capture_output=True,
			text=True,
			timeout=timeout,
		)
	except subprocess.TimeoutExpired:
		return {
			'ok': False,
			'helper_available': True,
			'error': f'SMB {action} timed out after {timeout}s.',
		}
	except OSError as e:
		return {
			'ok': False,
			'helper_available': True,
			'error': f'Failed to run SMB helper: {e}',
		}

	if res.returncode == 0:
		return {
			'ok': True,
			'helper_available': True,
			'message': (res.stdout or '').strip() or f'SMB {action} succeeded.',
		}

	err = (res.stderr or res.stdout or '').strip() or f'SMB helper exited with code {res.returncode}.'
	return {
		'ok': False,
		'helper_available': True,
		'error': err,
	}


def mount_smb(smb_config: dict) -> dict:
	with _mount_lock:
		return _run_smb_helper('mount', smb_config)


def unmount_smb(mountpoint: str) -> dict:
	with _mount_lock:
		return _run_smb_helper('umount', {'mountpoint': mountpoint})


def test_smb_connection(smb_config: dict) -> dict:
	return _run_smb_helper('test', smb_config)


def ensure_smb_mounted(smb_config: dict) -> dict:
	"""Auto-mount the configured SMB share if enabled and not currently mounted."""
	if not isinstance(smb_config, dict) or not smb_config.get('enabled'):
		return {'ok': True, 'skipped': True, 'message': 'SMB auto-mount disabled.'}

	share = normalize_smb_share(smb_config.get('share', ''))
	mountpoint = os.path.normpath(smb_config.get('mountpoint', '/mnt/data') or '/mnt/data')
	if not share:
		return {'ok': False, 'error': 'SMB share path is not configured.'}

	if os.path.ismount(mountpoint):
		return {'ok': True, 'already_mounted': True, 'message': f'{mountpoint} is already mounted.'}

	return mount_smb(smb_config)
