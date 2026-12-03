import csv
import io
import math
import os
import re
from datetime import datetime, timedelta, timezone
from threading import Thread
from flask import Blueprint, current_app, render_template, g, abort, request, jsonify, Response
from sqlalchemy import or_
from settings import settings
from webdaemon.barcodeparser import Decoder, EDITABLE_CATEGORIES
from webdaemon.database import test_db_connection, reconnect_database
from webdaemon.model import AuditLog
from webdaemon.status import servicemonitor
from webdaemon.audit import safe_record_config_change

blueprint = Blueprint("admin", __name__, url_prefix="/admin")

ENV_PLACEHOLDER_RE = re.compile(r'^\$\{[^}]+\}$')

GENERAL_GROUPS = [
	{
		'id': 'auth',
		'title': 'Authentication & Sessions',
		'icon': 'fa-user-lock',
		'fields': [
			{
				'key': 'adminpwd',
				'label': 'Admin Password',
				'type': 'password',
				'default': 'admin',
				'description': 'Password required to sign in as the admin user.',
			},
			{
				'key': 'user_min',
				'label': 'Minimum Username Length',
				'type': 'int',
				'min': 1,
				'default': 4,
				'description': 'Minimum number of characters allowed for non-admin operator usernames.',
			},
			{
				'key': 'user_max',
				'label': 'Maximum Username Length',
				'type': 'int',
				'min': 1,
				'default': 8,
				'description': 'Maximum number of characters allowed for non-admin operator usernames.',
			},
			{
				'key': 'timeout',
				'label': 'Session Timeout (seconds)',
				'type': 'int',
				'min': 10,
				'default': 3600,
				'description': 'Inactivity timeout in seconds before users are automatically logged out.',
			},
			{
				'key': 'grace_period',
				'label': 'Edit Grace Period (seconds)',
				'type': 'int',
				'min': 0,
				'default': 3600,
				'description': 'Time window in seconds during which the registering user can still edit a plate.',
			},
		],
	},
	{
		'id': 'storage',
		'title': 'Storage & Filesystem',
		'icon': 'fa-hdd',
		'fields': [
			{
				'key': 'mountpoint',
				'label': 'Storage Mountpoint',
				'type': 'text',
				'default': '/mnt/data',
				'description': 'Mountpoint checked by the service monitor for the navbar storage status indicator.',
			},
			{
				'key': 'savepath',
				'label': 'Image Save Path',
				'type': 'text',
				'default': '/mnt/data/Data/Colonizer/',
				'description': 'Directory where captured photos are written on disk.',
			},
		],
	},
	{
		'id': 'workflow',
		'title': 'Scanning & Positive Control',
		'icon': 'fa-vial',
		'fields': [
			{
				'key': 'autocount',
				'label': 'Auto-count Colonies',
				'type': 'bool',
				'default': True,
				'description': 'Automatically run AI colony detection (HIVE) when a settleplate is scanned.',
			},
			{
				'key': 'sameuser',
				'label': 'Warn on Same User',
				'type': 'bool',
				'default': True,
				'description': 'Show a warning when the same user who registered a plate attempts to scan/count it.',
			},
			{
				'key': 'positive_test_required',
				'label': 'Require Positive Control Test',
				'type': 'bool',
				'default': True,
				'description': 'Check that a positive control plate (counts > 0) exists for the lot before registering.',
			},
			{
				'key': 'positive_test_prefix',
				'label': 'Positive Test Batch Prefix',
				'type': 'text',
				'default': '',
				'description': 'Prefix prepended to the plate lot number when searching for a positive control batch.',
			},
			{
				'key': 'positive_test_location',
				'label': 'Positive Test Location',
				'type': 'text',
				'default': 'PositiveTest',
				'description': 'Location name used/suggested when registering a positive control test plate.',
			},
		],
	},
	{
		'id': 'server',
		'title': 'Server & Audit',
		'icon': 'fa-server',
		'fields': [
			{
				'key': 'testserver',
				'label': 'Test Server Mode',
				'type': 'bool',
				'default': False,
				'description': 'Displays the [TEST SERVER] banner and test theme styling in the web interface.',
			},
			{
				'key': 'audit_log_creation',
				'label': 'Audit Log Plate Creation',
				'type': 'bool',
				'default': False,
				'description': 'Also log initial plate registration (CREATE) and scan (SCAN) events in AUDIT_LOG. Edits, invalidations, config changes, and logins are always logged.',
			},
			{
				'key': 'audit_log_image_capture',
				'label': 'Audit Log Camera Captures',
				'type': 'bool',
				'default': False,
				'description': 'Log photos saved via /images/capture with full file path, SHA-256 hash, username, and timestamp in AUDIT_LOG.',
			},
		],
	},
]

GENERAL_FIELD_MAP = {
	field['key']: field
	for group in GENERAL_GROUPS
	for field in group['fields']
}

DB_FIELDS = [
	{
		'key': 'db_type',
		'label': 'Database Type',
		'type': 'select',
		'options': [
			('mssql', 'Microsoft SQL Server (mssql)'),
			('postgresql', 'PostgreSQL (postgresql)'),
		],
		'required': False,
		'placeholder': 'mssql',
		'description': 'Database backend engine: mssql (pyodbc) or postgresql (psycopg2).',
	},
	{
		'key': 'driver',
		'label': 'ODBC Driver',
		'type': 'text',
		'required': False,
		'placeholder': 'e.g. ODBC Driver 18 for SQL Server or psycopg2',
		'description': 'ODBC driver name for MSSQL (required for mssql; optional/psycopg2 for postgresql).',
	},
	{
		'key': 'host',
		'label': 'Host',
		'type': 'text',
		'required': True,
		'placeholder': 'e.g. sql.example.com or 10.0.0.5',
		'description': 'Hostname or IP address of the SQL server (supports ${ENV_VAR} placeholders).',
	},
	{
		'key': 'port',
		'label': 'Port',
		'type': 'port',
		'required': True,
		'placeholder': '1433',
		'description': 'TCP port of the SQL server (typically 1433 for MSSQL).',
	},
	{
		'key': 'dbname',
		'label': 'Database Name',
		'type': 'text',
		'required': True,
		'placeholder': 'e.g. settleplate',
		'description': 'Target database name on the SQL server.',
	},
	{
		'key': 'user',
		'label': 'Username',
		'type': 'text',
		'required': True,
		'placeholder': 'Database login username',
		'description': 'SQL account username used to authenticate.',
	},
	{
		'key': 'password',
		'label': 'Password',
		'type': 'password',
		'required': False,
		'placeholder': 'Database login password',
		'description': 'SQL account password used to authenticate.',
	},
	{
		'key': 'table',
		'label': 'Table Name',
		'type': 'text',
		'required': True,
		'placeholder': 'SETTLEPLATE',
		'description': 'Database table storing settleplate records (checked during connection test).',
	},
	{
		'key': 'arg',
		'label': 'Extra Arguments',
		'type': 'text',
		'required': False,
		'placeholder': 'Optional connection parameters',
		'description': 'Optional extra driver arguments stored in the configuration.',
	},
]

DB_FIELD_MAP = {field['key']: field for field in DB_FIELDS}


def _validate_general_payload(incoming: dict):
	cleaned = {}
	field_errors = {}

	for key, spec in GENERAL_FIELD_MAP.items():
		val = incoming.get(key)
		ftype = spec['type']

		if ftype == 'bool':
			if isinstance(val, bool):
				cleaned[key] = val
			elif isinstance(val, str) and val.lower() in ('true', 'false'):
				cleaned[key] = val.lower() == 'true'
			else:
				field_errors[key] = 'Must be true or false.'
		elif ftype == 'int':
			if isinstance(val, bool) or val is None or str(val).strip() == '':
				field_errors[key] = 'Must be a valid integer.'
				continue
			try:
				num = int(str(val).strip())
			except ValueError:
				field_errors[key] = 'Must be a valid integer.'
				continue
			min_val = spec.get('min')
			if min_val is not None and num < min_val:
				field_errors[key] = f'Must be at least {min_val}.'
				continue
			cleaned[key] = num
		else:
			if val is None:
				val = ''
			if not isinstance(val, str):
				field_errors[key] = 'Must be a text value.'
				continue
			if key in ('adminpwd', 'mountpoint', 'savepath') and val.strip() == '':
				field_errors[key] = 'This field is required.'
				continue
			cleaned[key] = val

	if 'user_min' in cleaned and 'user_max' in cleaned:
		if cleaned['user_max'] < cleaned['user_min']:
			field_errors['user_max'] = 'Must be greater than or equal to Minimum Username Length.'

	if cleaned.get('positive_test_required') and not cleaned.get('positive_test_location', '').strip():
		field_errors['positive_test_location'] = 'Required when Positive Control Test is enabled.'

	if cleaned.get('db_type', '').lower() not in ('postgresql', 'postgres') and not cleaned.get('driver', '').strip():
		field_errors['driver'] = 'ODBC Driver is required for MSSQL.'

	return cleaned, field_errors


def _validate_db_payload(incoming: dict):
	cleaned = {}
	field_errors = {}

	for key, spec in DB_FIELD_MAP.items():
		val = incoming.get(key)
		ftype = spec['type']
		required = spec.get('required', False)

		if ftype == 'port':
			if isinstance(val, bool) or val is None or str(val).strip() == '':
				if required:
					field_errors[key] = 'Port is required.'
				continue
			sval = str(val).strip()
			if ENV_PLACEHOLDER_RE.match(sval):
				cleaned[key] = sval
			else:
				try:
					port_num = int(sval)
					if not (1 <= port_num <= 65535):
						field_errors[key] = 'Port must be between 1 and 65535.'
					else:
						cleaned[key] = port_num
				except ValueError:
					field_errors[key] = 'Port must be an integer (1-65535) or ${ENV_VAR}.'
		else:
			if val is None:
				val = ''
			if not isinstance(val, str):
				val = str(val)
			if required and val.strip() == '':
				field_errors[key] = f"{spec['label']} is required."
				continue
			cleaned[key] = val if key == 'password' else val.strip()

	if cleaned.get('db_type', '').lower() not in ('postgresql', 'postgres') and not cleaned.get('driver', '').strip():
		field_errors['driver'] = 'ODBC Driver is required for MSSQL.'

	return cleaned, field_errors


@blueprint.route('/settings', methods=['GET'])
def admin_settings():
	if not g.isAdmin:
		abort(404)

	current_general = settings['general']
	general_config = {}
	for key, spec in GENERAL_FIELD_MAP.items():
		general_config[key] = current_general.get(key, spec['default'])

	return render_template(
		'settings.html',
		general_config=general_config,
		general_groups=GENERAL_GROUPS,
	)


@blueprint.route('/settings/save', methods=['POST'])
def admin_settings_save():
	if not g.isAdmin:
		return jsonify({'error': 'Admin access required'}), 403

	payload = request.get_json(silent=True) or {}
	incoming = payload.get('general')
	if not isinstance(incoming, dict):
		return jsonify({'ok': False, 'error': 'Invalid request payload: expected general object.'}), 400

	cleaned, field_errors = _validate_general_payload(incoming)
	if field_errors:
		return jsonify({
			'ok': False,
			'error': 'Please fix the highlighted fields before saving.',
			'field_errors': field_errors,
		}), 400

	old_general = dict(settings['general'])
	updated_general = dict(old_general)
	updated_general.update(cleaned)
	settings['general'] = updated_general
	backup_path = settings.save()
	current_app.config['PERMANENT_SESSION_LIFETIME'] = updated_general['timeout']
	safe_record_config_change(
		'general',
		old_general,
		updated_general,
		entity_id=os.path.basename(settings._filepath),
		reason=payload.get('reason'),
	)

	return jsonify({
		'ok': True,
		'general': {key: updated_general[key] for key in GENERAL_FIELD_MAP},
		'saved_file': os.path.basename(settings._filepath),
		'backup_file': os.path.basename(backup_path),
	})


@blueprint.route('/database', methods=['GET'])
def admin_database():
	if not g.isAdmin:
		abort(404)

	current_db = settings['db']
	db_config = {key: current_db.get(key, '') for key in DB_FIELD_MAP}
	if not db_config.get('db_type'):
		db_config['db_type'] = 'postgresql' if str(db_config.get('driver', '')).lower() == 'psycopg2' else 'mssql'
	return render_template(
		'database.html',
		db_config=db_config,
		db_fields=DB_FIELDS,
	)


@blueprint.route('/database/test', methods=['POST'])
def admin_database_test():
	if not g.isAdmin:
		return jsonify({'error': 'Admin access required'}), 403

	payload = request.get_json(silent=True) or {}
	incoming = payload.get('db')
	if not isinstance(incoming, dict):
		return jsonify({'ok': False, 'error': 'Invalid request payload: expected db object.'}), 400

	cleaned, field_errors = _validate_db_payload(incoming)
	if field_errors:
		return jsonify({
			'ok': False,
			'error': 'Please fix the highlighted fields before testing.',
			'field_errors': field_errors,
		}), 400

	result = test_db_connection(cleaned, timeout=5)
	return jsonify(result)


@blueprint.route('/database/save', methods=['POST'])
def admin_database_save():
	if not g.isAdmin:
		return jsonify({'error': 'Admin access required'}), 403

	payload = request.get_json(silent=True) or {}
	incoming = payload.get('db')
	if not isinstance(incoming, dict):
		return jsonify({'ok': False, 'error': 'Invalid request payload: expected db object.'}), 400

	cleaned, field_errors = _validate_db_payload(incoming)
	if field_errors:
		return jsonify({
			'ok': False,
			'error': 'Please fix the highlighted fields before saving.',
			'field_errors': field_errors,
		}), 400

	old_db = dict(settings['db'])
	updated_db = dict(old_db)
	for key, val in cleaned.items():
		if key == 'arg' and val == '' and 'arg' not in updated_db:
			continue
		updated_db[key] = val
	settings['db'] = updated_db
	backup_path = settings.save()

	app_obj = current_app._get_current_object()
	reconnect_database(app_obj)
	if servicemonitor._app is not None:
		Thread(target=servicemonitor.check_services, daemon=True).start()
	safe_record_config_change(
		'db',
		old_db,
		updated_db,
		entity_id=os.path.basename(settings._filepath),
		reason=payload.get('reason'),
	)

	return jsonify({
		'ok': True,
		'db': {key: updated_db.get(key, '') for key in DB_FIELD_MAP},
		'saved_file': os.path.basename(settings._filepath),
		'backup_file': os.path.basename(backup_path),
	})


@blueprint.route('/barcodes', methods=['GET'])
def admin_barcodes():
	if not g.isAdmin:
		abort(404)

	regex_settings = settings['regex']
	regex_config = {cat: list(regex_settings.get(cat, [])) for cat in EDITABLE_CATEGORIES}
	user_regex = list(regex_settings.get('user', []))
	return render_template('barcodes.html', regex_config=regex_config, user_regex=user_regex)


@blueprint.route('/barcodes/test', methods=['POST'])
def admin_barcodes_test():
	if not g.isAdmin:
		return jsonify({'error': 'Admin access required'}), 403

	payload = request.get_json(silent=True) or {}
	barcode = payload.get('barcode', '')
	if not isinstance(barcode, str):
		return jsonify({'error': 'barcode must be a string'}), 400

	raw_regex = payload.get('regex')
	draft_regex = None
	if raw_regex is not None:
		if not isinstance(raw_regex, dict):
			return jsonify({'error': 'regex must be an object'}), 400
		draft_regex = {cat: raw_regex.get(cat, []) for cat in EDITABLE_CATEGORIES}

	return jsonify(Decoder.parse_detailed(barcode, regex_config=draft_regex))


@blueprint.route('/barcodes/save', methods=['POST'])
def admin_barcodes_save():
	if not g.isAdmin:
		return jsonify({'error': 'Admin access required'}), 403

	payload = request.get_json(silent=True) or {}
	incoming = payload.get('regex')
	if not isinstance(incoming, dict):
		return jsonify({'ok': False, 'error': 'Invalid request payload: expected regex object.'}), 400

	cleaned, errors, warnings = Decoder.validate_regex_config(incoming, categories=EDITABLE_CATEGORIES)
	if errors:
		return jsonify({
			'ok': False,
			'error': 'Invalid regular expression(s). Fix highlighted errors before saving.',
			'pattern_errors': errors,
		}), 400

	old_regex = dict(settings['regex'])
	updated_regex = dict(old_regex)
	for cat in EDITABLE_CATEGORIES:
		updated_regex[cat] = cleaned[cat]
	settings['regex'] = updated_regex
	backup_path = settings.save()
	Decoder.update_regexp()
	safe_record_config_change(
		'regex',
		old_regex,
		updated_regex,
		entity_id=os.path.basename(settings._filepath),
		reason=payload.get('reason'),
	)

	return jsonify({
		'ok': True,
		'regex': {cat: updated_regex[cat] for cat in EDITABLE_CATEGORIES},
		'warnings': warnings,
		'saved_file': os.path.basename(settings._filepath),
		'backup_file': os.path.basename(backup_path),
	})


AUDIT_ACTIONS = ['CREATE', 'SCAN', 'CAPTURE', 'UPDATE', 'INVALIDATE', 'DELETE', 'CONFIG_CHANGE', 'LOGIN', 'LOGIN_FAILED', 'LOGOUT']
AUDIT_ENTITY_TYPES = ['Settleplate', 'ImageCapture', 'Config:general', 'Config:db', 'Config:regex', 'Config:camera', 'Auth']


def _build_audit_query(args):
	query = AuditLog.query
	from_date = (args.get('from_date') or '').strip()
	to_date = (args.get('to_date') or '').strip()
	username = (args.get('username') or '').strip()
	action = (args.get('action') or '').strip()
	entity_type = (args.get('entity_type') or '').strip()
	search_q = (args.get('q') or '').strip()

	if from_date:
		try:
			dt_from = datetime.strptime(from_date, '%Y-%m-%d')
			query = query.filter(AuditLog.Timestamp >= dt_from)
		except ValueError:
			pass
	if to_date:
		try:
			dt_to = datetime.strptime(to_date, '%Y-%m-%d') + timedelta(days=1)
			query = query.filter(AuditLog.Timestamp < dt_to)
		except ValueError:
			pass
	if username:
		query = query.filter(AuditLog.Username.ilike(f'%{username}%'))
	if action:
		query = query.filter(AuditLog.Action == action)
	if entity_type:
		query = query.filter(AuditLog.EntityType == entity_type)
	if search_q:
		like_q = f'%{search_q}%'
		query = query.filter(or_(
			AuditLog.EntityID.ilike(like_q),
			AuditLog.FieldName.ilike(like_q),
			AuditLog.OldValue.ilike(like_q),
			AuditLog.NewValue.ilike(like_q),
			AuditLog.Reason.ilike(like_q),
		))

	filters = {
		'from_date': from_date,
		'to_date': to_date,
		'username': username,
		'action': action,
		'entity_type': entity_type,
		'q': search_q,
	}
	return query.order_by(AuditLog.Timestamp.desc(), AuditLog.ID.desc()), filters


@blueprint.route('/audit', methods=['GET'])
def admin_audit():
	if not g.isAdmin:
		abort(404)

	per_page = 50
	try:
		page = max(1, int(request.args.get('page', 1)))
	except ValueError:
		page = 1

	query, filters = _build_audit_query(request.args)
	total_count = query.count()
	total_pages = max(1, math.ceil(total_count / per_page))
	page = min(page, total_pages)
	entries = query.offset((page - 1) * per_page).limit(per_page).all()

	return render_template(
		'audit.html',
		entries=entries,
		page=page,
		total_pages=total_pages,
		total_count=total_count,
		filters=filters,
		actions=AUDIT_ACTIONS,
		entity_types=AUDIT_ENTITY_TYPES,
	)


@blueprint.route('/audit/export', methods=['GET'])
def admin_audit_export():
	if not g.isAdmin:
		abort(404)

	query, _ = _build_audit_query(request.args)
	entries = query.all()

	buf = io.StringIO()
	writer = csv.writer(buf)
	writer.writerow([
		'ID', 'Timestamp_UTC', 'Username', 'Action', 'EntityType',
		'EntityID', 'FieldName', 'OldValue', 'NewValue', 'Reason',
		'RemoteAddr', 'AppVersion',
	])
	for e in entries:
		writer.writerow([
			e.ID,
			e.Timestamp.strftime('%Y-%m-%d %H:%M:%S') if e.Timestamp else '',
			e.Username or '',
			e.Action or '',
			e.EntityType or '',
			e.EntityID or '',
			e.FieldName or '',
			'' if e.OldValue is None else e.OldValue,
			'' if e.NewValue is None else e.NewValue,
			e.Reason or '',
			e.RemoteAddr or '',
			e.AppVersion or '',
		])

	filename = f"colonizer_audit_{datetime.now(timezone.utc).strftime('%Y-%m-%d')}.csv"
	return Response(
		buf.getvalue(),
		mimetype='text/csv; charset=utf-8',
		headers={'Content-Disposition': f'attachment; filename="{filename}"'},
	)
