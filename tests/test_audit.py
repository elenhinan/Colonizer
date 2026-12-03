import csv
import importlib.util
import io
import os
import shutil
import sys
import tempfile
import types
import unittest
from datetime import datetime
from flask import Flask, g

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
	sys.path.insert(0, REPO_ROOT)

from settings import settings


def _load_isolated_audit_modules(config_path):
	"""Load database, model, audit, and route modules without triggering webdaemon/__init__.py."""
	settings.set_path(config_path)
	assert settings.load(), f"Failed to load temp settings from {config_path}"

	for mod_name in list(sys.modules.keys()):
		if mod_name == 'webdaemon' or mod_name.startswith('webdaemon.'):
			sys.modules.pop(mod_name, None)

	pkg = types.ModuleType('webdaemon')
	pkg.__path__ = [os.path.join(REPO_ROOT, 'webdaemon')]
	sys.modules['webdaemon'] = pkg

	def _load(full_name, rel_path):
		spec = importlib.util.spec_from_file_location(full_name, os.path.join(REPO_ROOT, rel_path))
		mod = importlib.util.module_from_spec(spec)
		sys.modules[full_name] = mod
		spec.loader.exec_module(mod)
		return mod

	version_mod = _load('webdaemon.version', 'webdaemon/version.py')
	pkg.__version__ = version_mod.__version__
	db_mod = _load('webdaemon.database', 'webdaemon/database.py')
	model_mod = _load('webdaemon.model', 'webdaemon/model.py')
	audit_mod = _load('webdaemon.audit', 'webdaemon/audit.py')
	_load('webdaemon.auth', 'webdaemon/auth.py')
	_load('webdaemon.ntptools', 'webdaemon/ntptools.py')
	bp_mod = _load('webdaemon.barcodeparser', 'webdaemon/barcodeparser.py')

	# Stub servicemonitor to avoid background thread/ZMQ
	status_mod = types.ModuleType('webdaemon.status')
	status_mod.servicemonitor = types.SimpleNamespace(_app=None, check_services=lambda: None)
	sys.modules['webdaemon.status'] = status_mod

	routes_pkg = types.ModuleType('webdaemon.routes')
	routes_pkg.__path__ = [os.path.join(REPO_ROOT, 'webdaemon', 'routes')]
	sys.modules['webdaemon.routes'] = routes_pkg

	admin_mod = _load('webdaemon.routes.admin', 'webdaemon/routes/admin.py')
	edit_mod = _load('webdaemon.routes.edit', 'webdaemon/routes/edit.py')
	list_mod = _load('webdaemon.routes.list', 'webdaemon/routes/list.py')
	register_mod = _load('webdaemon.routes.register', 'webdaemon/routes/register.py')
	users_mod = _load('webdaemon.routes.users', 'webdaemon/routes/users.py')

	return db_mod, model_mod, audit_mod, admin_mod, edit_mod, list_mod, register_mod, users_mod


class AuditTrailTestCase(unittest.TestCase):

	def setUp(self):
		self.tmpdir = tempfile.TemporaryDirectory()
		self.config_path = os.path.join(self.tmpdir.name, 'default.json')
		shutil.copyfile(os.path.join(REPO_ROOT, 'config', 'default.json'), self.config_path)

		(
			self.db_mod,
			self.model_mod,
			self.audit_mod,
			self.admin_mod,
			self.edit_mod,
			self.list_mod,
			self.register_mod,
			self.users_mod,
		) = _load_isolated_audit_modules(self.config_path)

		self.app = Flask(
			__name__,
			template_folder=os.path.join(REPO_ROOT, 'webdaemon', 'templates'),
			static_folder=os.path.join(REPO_ROOT, 'webdaemon', 'static'),
		)
		self.app.config['SECRET_KEY'] = 'test-secret'
		self.app.config['WTF_CSRF_ENABLED'] = False
		self.app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
		self.app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

		self.db_mod.db.init_app(self.app)
		with self.app.app_context():
			self.db_mod.db.create_all()

		self.app.register_blueprint(self.admin_mod.blueprint)
		self.app.register_blueprint(self.edit_mod.blueprint)
		self.app.register_blueprint(self.list_mod.blueprint)
		self.app.register_blueprint(self.register_mod.blueprint)
		self.app.register_blueprint(self.users_mod.blueprint)

		@self.app.route('/', endpoint='index')
		def _dummy_index():
			return 'index'

		self.is_admin = True
		self.username = 'admin'

		@self.app.before_request
		def _inject_g():
			if self.is_admin is not None:
				g.isAdmin = self.is_admin
			if self.username is not None:
				g.username = self.username
			g.testserver = True
			g.timeout = 3600
			g.version = 'test'
			g.status = {'camera': False, 'sql': True, 'storage': True}

		self.client = self.app.test_client()
		with self.client.session_transaction() as sess:
			sess['user'] = 'admin'

	def tearDown(self):
		self.tmpdir.cleanup()

	def test_audit_log_is_immutable(self):
		AuditLog = self.model_mod.AuditLog
		db = self.db_mod.db
		with self.app.app_context():
			entry = self.audit_mod.record_event(
				action='CREATE',
				entity_type='Settleplate',
				entity_id=1,
				reason='Initial entry',
				username='qauser',
				commit=True,
			)
			entry.Reason = 'Tampered'
			with self.assertRaises(PermissionError):
				db.session.commit()
			db.session.rollback()

			entry = AuditLog.query.get(entry.ID)
			db.session.delete(entry)
			with self.assertRaises(PermissionError):
				db.session.commit()
			db.session.rollback()

	def test_sensitive_fields_are_redacted(self):
		AuditLog = self.model_mod.AuditLog
		with self.app.app_context():
			self.audit_mod.record_field_changes(
				action='CONFIG_CHANGE',
				entity_type='Config:general',
				entity_id='default.json',
				old_dict={'adminpwd': 'oldsecret', 'timeout': 3600},
				new_dict={'adminpwd': 'newsecret', 'timeout': 1800},
				username='admin',
				commit=True,
			)
			rows = {r.FieldName: r for r in AuditLog.query.all()}
			self.assertEqual(rows['adminpwd'].OldValue, '***')
			self.assertEqual(rows['adminpwd'].NewValue, '***')
			self.assertEqual(rows['timeout'].OldValue, '3600')
			self.assertEqual(rows['timeout'].NewValue, '1800')

	def test_edit_and_delete_require_reason_and_record_audit(self):
		Settleplate = self.model_mod.Settleplate
		AuditLog = self.model_mod.AuditLog
		db = self.db_mod.db

		with self.app.app_context():
			raw_img = b'\xff\xd8\xff\xe0fake-jpeg-bytes'
			img_hash = self.audit_mod.compute_image_hash(raw_img)
			sp = Settleplate(
				Username='oper1',
				Barcode='1234567890',
				Batch='ABC1234567',
				Location='RoomA',
				Counts=5,
				Image=raw_img,
				ImageHash=img_hash,
			)
			# New Settleplate should have whole-second ScanDate (no microseconds)
			self.assertEqual(sp.ScanDate.microsecond, 0)
			# Simulate legacy DB row with fractional seconds to verify audit diff ignores microseconds
			sp.ScanDate = datetime(2026, 12, 3, 12, 0, 0, 654321)
			db.session.add(sp)
			db.session.commit()
			sp_id = sp.ID

		# Update without reason should be rejected
		resp = self.client.post(f'/settleplate/{sp_id}', data={
			'send': 'update',
			'Username': 'oper1',
			'ScanDate': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
			'Barcode': '1234567890',
			'Batch': 'ABC1234567',
			'Location': 'RoomB',
			'Counts': '7',
			'Colonies': '',
			'audit_reason': '   ',
		})
		self.assertEqual(resp.status_code, 200)
		self.assertIn(b'A reason for change is required', resp.data)
		with self.app.app_context():
			self.assertEqual(Settleplate.query.get(sp_id).Counts, 5)
			self.assertEqual(AuditLog.query.count(), 0)

		# Update WITH reason succeeds and logs changed fields (ignoring ScanDate microseconds)
		resp = self.client.post(f'/settleplate/{sp_id}', data={
			'send': 'update',
			'Username': 'oper1',
			'ScanDate': '2026-12-03 12:00:00',
			'Barcode': '1234567890',
			'Batch': 'ABC1234567',
			'Location': 'RoomB',
			'Counts': '7',
			'Colonies': '',
			'audit_reason': 'Manual recount after review',
		})
		self.assertEqual(resp.status_code, 200)
		self.assertIn(b'Settleplate updated', resp.data)
		self.assertIn(b'Audit History', resp.data)
		with self.app.app_context():
			self.assertEqual(Settleplate.query.get(sp_id).Counts, 7)
			logs = AuditLog.query.filter_by(Action='UPDATE', EntityID=str(sp_id)).all()
			fields = {l.FieldName: (l.OldValue, l.NewValue, l.Reason) for l in logs}
			self.assertNotIn('ScanDate', fields)
			self.assertEqual(fields['Counts'], ('5', '7', 'Manual recount after review'))
			self.assertEqual(fields['Location'], ('RoomA', 'RoomB', 'Manual recount after review'))

		# Invalidate WITH reason moves row from SETTLEPLATE to immutable SETTLEPLATE_DELETED
		SettleplateDeleted = self.model_mod.SettleplateDeleted
		resp = self.client.post(f'/settleplate/{sp_id}', data={
			'send': 'invalidate',
			'audit_reason': 'Blurry photo - retaking',
		})
		self.assertEqual(resp.status_code, 302)
		with self.app.app_context():
			# Removed from active SETTLEPLATE table (LIMS won't see it)
			self.assertIsNone(Settleplate.query.get(sp_id))
			# Preserved in immutable SETTLEPLATE_DELETED archive with image & hash
			archived = SettleplateDeleted.query.filter_by(OriginalID=sp_id).one()
			self.assertEqual(archived.Image, raw_img)
			self.assertEqual(archived.ImageHash, img_hash)
			self.assertEqual(archived.DeletedBy, 'admin')
			self.assertEqual(archived.DeleteReason, 'Blurry photo - retaking')
			inv_log = AuditLog.query.filter_by(Action='INVALIDATE', EntityID=str(sp_id)).one()
			self.assertEqual(inv_log.Reason, 'Blurry photo - retaking')
			self.assertIn('RoomB', inv_log.OldValue)

			# Archive table is immutable
			archived.DeleteReason = 'Tampered'
			with self.assertRaises(PermissionError):
				db.session.commit()
			db.session.rollback()

			archived = SettleplateDeleted.query.filter_by(OriginalID=sp_id).one()
			db.session.delete(archived)
			with self.assertRaises(PermissionError):
				db.session.commit()
			db.session.rollback()

		# Archived record renders read-only banner and SHA-256 hash
		r_inv = self.client.get(f'/settleplate/{sp_id}')
		self.assertEqual(r_inv.status_code, 200)
		self.assertIn(b'Invalidated / Archived Record', r_inv.data)
		self.assertIn(img_hash.encode('ascii'), r_inv.data)

		# Hidden from default list, visible with show_invalidated=1
		r_list = self.client.get('/settleplate/list')
		self.assertNotIn(b'1234567890', r_list.data)
		r_list_all = self.client.get('/settleplate/list?show_invalidated=1')
		self.assertIn(b'1234567890', r_list_all.data)
		self.assertIn(b'Invalidated', r_list_all.data)

	def test_list_bulk_invalidation_requires_reason(self):
		Settleplate = self.model_mod.Settleplate
		SettleplateDeleted = self.model_mod.SettleplateDeleted
		AuditLog = self.model_mod.AuditLog
		db = self.db_mod.db

		with self.app.app_context():
			sp = Settleplate(Username='oper1', Barcode='9999999999', Batch='ABC1234567', Location='RoomC', Counts=2)
			db.session.add(sp)
			db.session.commit()
			sp_id = sp.ID

		# Missing reason rejected
		r_no_reason = self.client.post('/settleplate/list', data={'selected': [str(sp_id)], 'audit_reason': ''})
		self.assertEqual(r_no_reason.status_code, 200)
		self.assertIn(b'reason for invalidation is required', r_no_reason.data)
		with self.app.app_context():
			self.assertIsNotNone(Settleplate.query.get(sp_id))

		# With reason moves row to SETTLEPLATE_DELETED
		r_ok = self.client.post('/settleplate/list', data={'selected': [str(sp_id)], 'audit_reason': 'Batch cancelled'})
		self.assertEqual(r_ok.status_code, 200)
		with self.app.app_context():
			self.assertIsNone(Settleplate.query.get(sp_id))
			archived = SettleplateDeleted.query.filter_by(OriginalID=sp_id).one()
			self.assertEqual(archived.DeleteReason, 'Batch cancelled')
			inv_log = AuditLog.query.filter_by(Action='INVALIDATE', EntityID=str(sp_id)).one()
			self.assertEqual(inv_log.Reason, 'Batch cancelled')

	def test_admin_audit_viewer_and_csv_export(self):
		with self.app.app_context():
			self.audit_mod.record_event('CREATE', 'Settleplate', 42, new_value='plate42', username='alice', commit=True)
			self.audit_mod.record_event('LOGIN_FAILED', 'Auth', 'bob', reason='Wrong password', username='bob', commit=True)

		r = self.client.get('/admin/audit')
		self.assertEqual(r.status_code, 200)
		self.assertIn(b'Audit Trail', r.data)
		self.assertIn(b'alice', r.data)
		self.assertIn(b'LOGIN_FAILED', r.data)

		r_filtered = self.client.get('/admin/audit?action=LOGIN_FAILED')
		self.assertEqual(r_filtered.status_code, 200)
		self.assertIn(b'bob', r_filtered.data)
		self.assertNotIn(b'alice', r_filtered.data)

		r_csv = self.client.get('/admin/audit/export?action=CREATE')
		self.assertEqual(r_csv.status_code, 200)
		self.assertIn('text/csv', r_csv.content_type)
		rows = list(csv.reader(io.StringIO(r_csv.data.decode('utf-8'))))
		self.assertEqual(len(rows), 2)
		self.assertEqual(rows[0][0], 'ID')
		self.assertEqual(rows[1][2], 'alice')
		self.assertEqual(rows[1][3], 'CREATE')

		# Non-admin blocked
		User = self.model_mod.User
		with self.app.app_context():
			self.db_mod.db.session.add(User(Username='oper1', Role='operator', Enabled=True, PasswordHash='pbkdf2:sha256:1$x$y', MustChangePassword=False))
			self.db_mod.db.session.commit()
		with self.client.session_transaction() as sess:
			sess['user'] = 'oper1'
			sess['role'] = 'operator'
			sess['must_change_password'] = False
		self.is_admin = False
		self.assertEqual(self.client.get('/admin/audit').status_code, 404)
		self.assertEqual(self.client.get('/admin/audit/export').status_code, 404)

	def test_auth_events_logged(self):
		AuditLog = self.model_mod.AuditLog
		self.username = None
		self.is_admin = None
		with self.client.session_transaction() as sess:
			sess.clear()

		self.client.post('/login', data={'username': 'admin', 'password': 'wrong'})
		self.client.post('/login', data={'username': 'admin', 'password': 'admin'})
		self.client.get('/logout')

		with self.app.app_context():
			actions = [e.Action for e in AuditLog.query.filter_by(EntityType='Auth').order_by(AuditLog.ID.asc()).all()]
			self.assertEqual(actions, ['LOGIN_FAILED', 'LOGIN', 'LOGOUT'])

	def test_audit_log_creation_setting(self):
		AuditLog = self.model_mod.AuditLog

		# Default (False): registration does not write CREATE to AUDIT_LOG
		settings['general']['audit_log_creation'] = False
		r1 = self.client.post('/settleplate/register', json={
			'batch': 'ABC1234567',
			'serial': '12345678901234567825120100123456789012345678',
			'location': 'RoomA',
		})
		self.assertEqual(r1.status_code, 200)
		with self.app.app_context():
			self.assertEqual(AuditLog.query.filter_by(Action='CREATE').count(), 0)

		# Enabled (True): registration writes CREATE to AUDIT_LOG
		settings['general']['audit_log_creation'] = True
		r2 = self.client.post('/settleplate/register', json={
			'batch': 'ABC1234567',
			'serial': '98765432109876543225120100123456789012345678',
			'location': 'RoomB',
		})
		self.assertEqual(r2.status_code, 200)
		with self.app.app_context():
			self.assertEqual(AuditLog.query.filter_by(Action='CREATE').count(), 1)

	def test_audit_log_image_capture_setting(self):
		AuditLog = self.model_mod.AuditLog
		img_bytes = b'\xff\xd8\xff\xe0camera-capture-bytes'
		expected_hash = self.audit_mod.compute_image_hash(img_bytes)
		img_path = os.path.join(self.tmpdir.name, 'oper1-20261203_121000-ABC1234567.jpg')

		with self.app.app_context():
			# Disabled by default
			settings['general']['audit_log_image_capture'] = False
			res = self.audit_mod.safe_record_image_capture(
				filepath=img_path,
				image_bytes=img_bytes,
				batch='ABC1234567',
				capture_timestamp='2026-12-03T12:10:00',
				username='oper1',
			)
			self.assertIsNone(res)
			self.assertEqual(AuditLog.query.filter_by(Action='CAPTURE').count(), 0)

			# Enabled: records full path, SHA-256 hash, username, batch, timestamp
			settings['general']['audit_log_image_capture'] = True
			res = self.audit_mod.safe_record_image_capture(
				filepath=img_path,
				image_bytes=img_bytes,
				batch='ABC1234567',
				capture_timestamp='2026-12-03T12:10:00',
				username='oper1',
			)
			self.assertIsNotNone(res)
			entry = AuditLog.query.filter_by(Action='CAPTURE').one()
			self.assertEqual(entry.EntityType, 'ImageCapture')
			self.assertEqual(entry.EntityID, os.path.abspath(img_path))
			self.assertEqual(entry.FieldName, 'sha256')
			self.assertEqual(entry.NewValue, expected_hash)
			self.assertEqual(entry.Username, 'oper1')
			self.assertIn('ABC1234567', entry.Reason)
			self.assertIn('2026-12-03T12:10:00', entry.Reason)

	def test_colonies_bbox_rounded_on_create_and_update(self):
		Settleplate = self.model_mod.Settleplate
		db = self.db_mod.db
		raw = '[{"cert":1,"id":0,"label":0,"bbox":[0.3319,0.0485,0.37999999999999995,0.0804000001],"override":true}]'
		expected = '[{"cert":1,"id":0,"label":0,"bbox":[0.3319,0.0485,0.38,0.0804],"override":true}]'

		with self.app.app_context():
			sp = Settleplate(
				Username='oper1',
				Barcode='COL123',
				Batch='ABC1234567',
				Location='RoomA',
				Counts=1,
				Colonies=raw.encode('utf-8'),
			)
			self.assertEqual(sp.Colonies, expected)
			db.session.add(sp)
			db.session.commit()

			# Update path also rounds bbox
			sp.Colonies = '[{"cert":1,"id":0,"label":0,"bbox":[0.11111,0.22226,0.33334,0.44449],"override":true}]'
			self.assertEqual(
				sp.Colonies,
				'[{"cert":1,"id":0,"label":0,"bbox":[0.1111,0.2223,0.3333,0.4445],"override":true}]',
			)


if __name__ == '__main__':
	unittest.main()
