import hashlib
import json
import os
from datetime import date, datetime
from flask import current_app, g, has_request_context, request
from settings import settings
from webdaemon.database import db
from webdaemon.model import AuditLog, SettleplateDeleted, normalize_colonies_json

SENSITIVE_FIELDS = frozenset({'adminpwd', 'password', 'secret', 'secret_key'})

SETTLEPLATE_AUDIT_FIELDS = (
	'Username',
	'ScanDate',
	'Barcode',
	'Lot_no',
	'Expires',
	'Counts',
	'Location',
	'Batch',
	'ImageHash',
	'Colonies',
	'Version',
)


def should_audit_creation() -> bool:
	try:
		return bool(settings['general'].get('audit_log_creation', False))
	except Exception:
		return False


def should_audit_image_capture() -> bool:
	try:
		return bool(settings['general'].get('audit_log_image_capture', False))
	except Exception:
		return False


def compute_image_hash(image_bytes):
	if not image_bytes:
		return None
	if isinstance(image_bytes, memoryview):
		image_bytes = image_bytes.tobytes()
	return hashlib.sha256(image_bytes).hexdigest()


def _current_username(username=None) -> str:
	if username:
		return str(username)
	if has_request_context():
		user = getattr(g, 'username', None)
		if user:
			return str(user)
	return 'system'


def _current_remote_addr():
	if has_request_context():
		return request.remote_addr
	return None


def _is_sensitive(field_name) -> bool:
	if not field_name:
		return False
	lower = str(field_name).lower()
	return lower in SENSITIVE_FIELDS or lower.endswith('password') or lower.endswith('pwd')


def _serialize_value(value, field_name=None):
	if value is None:
		return None
	if _is_sensitive(field_name):
		return '***' if str(value) != '' else ''
	if isinstance(value, bytes):
		try:
			value = value.decode('utf-8')
		except UnicodeDecodeError:
			return f'<binary {len(value)} bytes>'
	if isinstance(value, datetime):
		return value.replace(microsecond=0).isoformat()
	if isinstance(value, date):
		return value.isoformat()
	if isinstance(value, (dict, list)):
		return json.dumps(value, sort_keys=True)
	if field_name == 'Colonies':
		return normalize_colonies_json(value)
	return str(value)


def snapshot_settleplate(sp) -> dict:
	snap = {}
	for field in SETTLEPLATE_AUDIT_FIELDS:
		snap[field] = _serialize_value(getattr(sp, field, None), field_name=field)
	return snap


def archive_and_delete_settleplate(sp, reason: str, username=None) -> SettleplateDeleted:
	"""Atomically move a Settleplate into SETTLEPLATE_DELETED and log the event (caller commits)."""
	user = _current_username(username)
	before = snapshot_settleplate(sp)
	raw_image = sp.Image
	img_hash = sp.ImageHash or compute_image_hash(raw_image)
	archived = SettleplateDeleted(
		OriginalID=sp.ID,
		Username=sp.Username,
		ScanDate=sp.ScanDate,
		Barcode=sp.Barcode,
		Lot_no=sp.Lot_no,
		Expires=sp.Expires,
		Counts=sp.Counts,
		Version=sp.Version,
		Location=sp.Location,
		Batch=sp.Batch,
		Image=raw_image,
		ImageHash=img_hash,
		Colonies=sp.Colonies,
		Exported=sp.Exported,
		DeletedBy=user,
		DeleteReason=reason.strip(),
	)
	db.session.add(archived)
	record_event(
		action='INVALIDATE',
		entity_type='Settleplate',
		entity_id=sp.ID,
		old_value=before,
		reason=reason,
		username=user,
		commit=False,
	)
	db.session.delete(sp)
	return archived


def record_event(
	action: str,
	entity_type: str,
	entity_id=None,
	field_name=None,
	old_value=None,
	new_value=None,
	reason=None,
	username=None,
	commit: bool = False,
) -> AuditLog:
	entry = AuditLog(
		Username=_current_username(username),
		Action=action,
		EntityType=entity_type,
		EntityID=None if entity_id is None else str(entity_id),
		FieldName=field_name,
		OldValue=_serialize_value(old_value, field_name=field_name),
		NewValue=_serialize_value(new_value, field_name=field_name),
		Reason=(reason.strip() if isinstance(reason, str) and reason.strip() else None),
		RemoteAddr=_current_remote_addr(),
	)
	db.session.add(entry)
	if commit:
		db.session.commit()
	return entry


def record_field_changes(
	action: str,
	entity_type: str,
	entity_id,
	old_dict: dict,
	new_dict: dict,
	reason=None,
	username=None,
	commit: bool = False,
	ignore_fields=None,
) -> list:
	ignore = set(ignore_fields or ())
	all_keys = sorted(set(old_dict.keys()) | set(new_dict.keys()))
	entries = []
	for key in all_keys:
		if key in ignore:
			continue
		old_raw = old_dict.get(key)
		new_raw = new_dict.get(key)
		old_str = _serialize_value(old_raw, field_name=None)
		new_str = _serialize_value(new_raw, field_name=None)
		if old_str == new_str:
			continue
		entries.append(
			record_event(
				action=action,
				entity_type=entity_type,
				entity_id=entity_id,
				field_name=key,
				old_value=old_raw,
				new_value=new_raw,
				reason=reason,
				username=username,
				commit=False,
			)
		)
	if commit and entries:
		db.session.commit()
	return entries


def safe_record_config_change(
	section: str,
	old_dict: dict,
	new_dict: dict,
	entity_id=None,
	reason=None,
	username=None,
) -> list:
	"""Record configuration diffs to AUDIT_LOG without failing config saves if SQL is offline."""
	try:
		entries = record_field_changes(
			action='CONFIG_CHANGE',
			entity_type=f'Config:{section}',
			entity_id=entity_id,
			old_dict=old_dict,
			new_dict=new_dict,
			reason=reason,
			username=username,
			commit=True,
		)
		return entries
	except Exception as e:
		db.session.rollback()
		if current_app:
			current_app.logger.warning(f"Could not write config audit log for {section}: {e}")
		return []


def safe_record_auth_event(action: str, username: str, reason=None):
	"""Record authentication events (LOGIN, LOGIN_FAILED, LOGOUT) without blocking auth if SQL is offline."""
	try:
		record_event(
			action=action,
			entity_type='Auth',
			entity_id=username,
			reason=reason,
			username=username or 'anonymous',
			commit=True,
		)
	except Exception as e:
		db.session.rollback()
		if current_app:
			current_app.logger.warning(f"Could not write auth audit log ({action}): {e}")


def safe_record_image_capture(filepath: str, image_bytes: bytes, batch=None, capture_timestamp=None, username=None):
	"""Record /images/capture file saves with full path and SHA-256 hash when enabled."""
	if not should_audit_image_capture():
		return None
	full_path = os.path.abspath(filepath)
	file_hash = compute_image_hash(image_bytes)
	details = []
	if batch:
		details.append(f"Batch: {batch}")
	if capture_timestamp:
		details.append(f"Captured: {capture_timestamp}")
	reason = ', '.join(details) if details else None
	try:
		return record_event(
			action='CAPTURE',
			entity_type='ImageCapture',
			entity_id=full_path,
			field_name='sha256',
			new_value=file_hash,
			reason=reason,
			username=username,
			commit=True,
		)
	except Exception as e:
		db.session.rollback()
		if current_app:
			current_app.logger.warning(f"Could not write image capture audit log for {full_path}: {e}")
		return None
