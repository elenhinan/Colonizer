import ctypes
import os
import re
import socket
import struct
import subprocess
import sys
import time
from datetime import datetime, timezone

NTP_DELTA = 2208988800  # Seconds between 1900-01-01 and 1970-01-01
NTP_HELPER_PATH = '/usr/local/sbin/colonizer-set-ntp'
HOST_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:-]{0,252}$')


def validate_ntp_settings(host, port):
	"""Validate NTP host and port; returns (cleaned_dict, field_errors)."""
	field_errors = {}
	cleaned = {}

	host_str = ('' if host is None else str(host)).strip()
	if not host_str:
		field_errors['host'] = 'NTP host is required.'
	elif not HOST_RE.match(host_str) or '..' in host_str:
		field_errors['host'] = 'Invalid hostname or IP address.'
	else:
		cleaned['host'] = host_str

	if isinstance(port, bool) or port is None or str(port).strip() == '':
		field_errors['port'] = 'NTP port is required.'
	else:
		try:
			port_num = int(str(port).strip())
			if not (1 <= port_num <= 65535):
				field_errors['port'] = 'Port must be between 1 and 65535.'
			else:
				cleaned['port'] = port_num
		except ValueError:
			field_errors['port'] = 'Port must be an integer (1-65535).'

	return cleaned, field_errors


def test_ntp_server(host: str, port: int = 123, timeout: float = 3.0) -> dict:
	"""Send a pure-Python SNTP (UDP) request to (host, port) and measure offset & latency."""
	cleaned, errors = validate_ntp_settings(host, port)
	if errors:
		return {'ok': False, 'error': next(iter(errors.values()))}

	target_host = cleaned['host']
	target_port = cleaned['port']
	packet = b'\x1b' + 47 * b'\x00'  # LI=0, VN=3, Mode=3 (client)

	sock = None
	try:
		infos = socket.getaddrinfo(target_host, target_port, type=socket.SOCK_DGRAM)
		af, socktype, proto, _, sockaddr = infos[0]
		sock = socket.socket(af, socktype, proto)
		sock.settimeout(timeout)

		t1_wall = time.time()
		t1_mono = time.perf_counter()
		sock.sendto(packet, sockaddr)
		data, _ = sock.recvfrom(1024)
		t4_mono = time.perf_counter()
		t4_wall = time.time()

		if len(data) < 48:
			return {'ok': False, 'error': f'Short NTP response ({len(data)} bytes).'}

		unpacked = struct.unpack('!BBBb11I', data[:48])
		stratum = unpacked[1]
		tx_sec = unpacked[13]
		tx_frac = unpacked[14]
		server_unix = (tx_sec - NTP_DELTA) + (tx_frac / (2 ** 32))

		latency_ms = round((t4_mono - t1_mono) * 1000, 1)
		midpoint_wall = (t1_wall + t4_wall) / 2.0
		offset_ms = round((server_unix - midpoint_wall) * 1000, 1)
		server_dt = datetime.fromtimestamp(server_unix, tz=timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')

		return {
			'ok': True,
			'host': target_host,
			'port': target_port,
			'latency_ms': latency_ms,
			'offset_ms': offset_ms,
			'stratum': stratum,
			'server_time_utc': server_dt,
		}
	except Exception as e:
		return {
			'ok': False,
			'host': target_host,
			'port': target_port,
			'error': str(e),
		}
	finally:
		if sock is not None:
			sock.close()


def _get_kernel_ntp_status(host_time_utc: str):
	"""Read Linux kernel NTP sync state via unprivileged adjtimex() (works inside Docker)."""
	if not sys.platform.startswith('linux'):
		return None

	class _Timeval(ctypes.Structure):
		_fields_ = [('tv_sec', ctypes.c_long), ('tv_usec', ctypes.c_long)]

	class _Timex(ctypes.Structure):
		_fields_ = [
			('modes', ctypes.c_uint), ('offset', ctypes.c_long), ('freq', ctypes.c_long),
			('maxerror', ctypes.c_long), ('esterror', ctypes.c_long), ('status', ctypes.c_int),
			('constant', ctypes.c_long), ('precision', ctypes.c_long), ('tolerance', ctypes.c_long),
			('time', _Timeval), ('tick', ctypes.c_long), ('ppsfreq', ctypes.c_long),
			('jitter', ctypes.c_long), ('shift', ctypes.c_int), ('stabil', ctypes.c_long),
			('jitcnt', ctypes.c_long), ('calcnt', ctypes.c_long), ('errcnt', ctypes.c_long),
			('stbcnt', ctypes.c_long), ('tai', ctypes.c_int),
			('_pad', ctypes.c_int * 11),
		]

	try:
		libc = ctypes.CDLL('libc.so.6')
		tx = _Timex()
		rc = libc.adjtimex(ctypes.byref(tx))
		if rc < 0:
			return None
		# Linux <sys/timex.h>: TIME_ERROR == 5, STA_UNSYNC == 0x0040
		synchronized = (rc != 5) and ((tx.status & 0x0040) == 0)
		return {
			'synchronized': synchronized,
			'backend': 'kernel-adjtimex',
			'source': 'host kernel clock',
			'stratum': None,
			'system_time': f'est error {tx.esterror / 1000.0:.3f} ms',
			'leap_status': 'Normal' if synchronized else 'Not synchronised',
			'host_time_utc': host_time_utc,
		}
	except Exception:
		return None


def get_host_ntp_status() -> dict:
	"""Read current host NTP synchronization status via chronyc or timedatectl (non-privileged)."""
	host_time_utc = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')

	# Prefer chronyc tracking
	try:
		res = subprocess.run(
			['chronyc', 'tracking'],
			capture_output=True,
			text=True,
			timeout=2,
			check=False,
		)
		if res.returncode == 0 and res.stdout:
			info = {}
			for line in res.stdout.splitlines():
				if ':' in line:
					k, v = line.split(':', 1)
					info[k.strip().lower()] = v.strip()
			leap = info.get('leap status', '').lower()
			stratum_raw = info.get('stratum', '')
			stratum = int(stratum_raw) if stratum_raw.isdigit() else None
			synchronized = (leap == 'normal') and (stratum is not None and 0 < stratum < 16)
			return {
				'synchronized': synchronized,
				'backend': 'chrony',
				'source': info.get('reference id', ''),
				'stratum': stratum,
				'system_time': info.get('system time', ''),
				'leap_status': info.get('leap status', ''),
				'host_time_utc': host_time_utc,
			}
	except Exception:
		pass

	# Fallback to timedatectl
	try:
		res = subprocess.run(
			['timedatectl', 'show', '-p', 'NTPSynchronized', '-p', 'NTP'],
			capture_output=True,
			text=True,
			timeout=2,
			check=False,
		)
		if res.returncode == 0 and res.stdout:
			props = {}
			for line in res.stdout.splitlines():
				if '=' in line:
					k, v = line.split('=', 1)
					props[k.strip()] = v.strip().lower()
			return {
				'synchronized': props.get('NTPSynchronized') == 'yes',
				'backend': 'systemd-timedated',
				'source': '',
				'stratum': None,
				'system_time': '',
				'leap_status': 'Normal' if props.get('NTPSynchronized') == 'yes' else 'Not synchronised',
				'host_time_utc': host_time_utc,
			}
	except Exception:
		pass

	# Fallback to unprivileged Linux kernel adjtimex() (works inside Docker containers)
	kernel_status = _get_kernel_ntp_status(host_time_utc)
	if kernel_status is not None:
		return kernel_status

	return {
		'synchronized': False,
		'backend': 'unavailable',
		'source': '',
		'stratum': None,
		'system_time': '',
		'leap_status': 'Unknown',
		'host_time_utc': host_time_utc,
	}


def apply_ntp_to_host(host: str, port: int, helper_path: str = NTP_HELPER_PATH) -> dict:
	"""Relay NTP host & port to the host OS via the restricted sudoers helper script."""
	cleaned, errors = validate_ntp_settings(host, port)
	if errors:
		return {'applied': False, 'message': next(iter(errors.values()))}

	if not os.path.isfile(helper_path):
		return {
			'applied': False,
			'message': f'Host NTP helper ({helper_path}) is not installed on this host; settings saved to config only.',
		}

	cmd = [helper_path, cleaned['host'], str(cleaned['port'])]
	if os.geteuid() != 0:
		cmd = ['sudo', '-n'] + cmd

	try:
		res = subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=False)
		if res.returncode == 0:
			return {'applied': True, 'message': (res.stdout or 'Host chrony configuration updated.').strip()}
		err = (res.stderr or res.stdout or f'exit code {res.returncode}').strip()
		return {'applied': False, 'message': f'Saved to config, but host NTP update failed: {err}'}
	except Exception as e:
		return {'applied': False, 'message': f'Saved to config, but host NTP update failed: {e}'}
