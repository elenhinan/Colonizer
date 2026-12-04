import importlib.util
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
from flask import Flask, g

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
	sys.path.insert(0, REPO_ROOT)

from settings import settings


def _load_isolated_smb_modules(config_path):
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
	_load('webdaemon.audit', 'webdaemon/audit.py')
	_load('webdaemon.auth', 'webdaemon/auth.py')
	_load('webdaemon.ntptools', 'webdaemon/ntptools.py')
	smb_mod = _load('webdaemon.smbtools', 'webdaemon/smbtools.py')
	_load('webdaemon.barcodeparser', 'webdaemon/barcodeparser.py')

	status_mod = types.ModuleType('webdaemon.status')
	status_mod.servicemonitor = types.SimpleNamespace(_app=None, check_services=lambda: None)
	sys.modules['webdaemon.status'] = status_mod

	routes_pkg = types.ModuleType('webdaemon.routes')
	routes_pkg.__path__ = [os.path.join(REPO_ROOT, 'webdaemon', 'routes')]
	sys.modules['webdaemon.routes'] = routes_pkg

	admin_mod = _load('webdaemon.routes.admin', 'webdaemon/routes/admin.py')
	return db_mod, model_mod, smb_mod, admin_mod


class SmbSettingsTestCase(unittest.TestCase):

	def setUp(self):
		self.tmpdir = tempfile.TemporaryDirectory()
		self.config_path = os.path.join(self.tmpdir.name, 'default.json')
		shutil.copyfile(os.path.join(REPO_ROOT, 'config', 'default.json'), self.config_path)

		self.db_mod, self.model_mod, self.smb_mod, self.admin_mod = _load_isolated_smb_modules(self.config_path)

		self.app = Flask(
			__name__,
			template_folder=os.path.join(REPO_ROOT, 'webdaemon', 'templates'),
			static_folder=os.path.join(REPO_ROOT, 'webdaemon', 'static'),
		)
		self.app.config['SECRET_KEY'] = 'test-secret'
		self.app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
		self.app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

		self.db_mod.db.init_app(self.app)
		with self.app.app_context():
			self.db_mod.db.create_all()

		self.app.register_blueprint(self.admin_mod.blueprint)

		self.is_admin = True

		@self.app.before_request
		def _inject_g():
			g.isAdmin = self.is_admin
			g.isObserver = False
			g.isDbUser = False
			g.username = 'admin' if self.is_admin else 'oper1'
			g.role = 'admin' if self.is_admin else 'operator'
			g.testserver = True
			g.timeout = 3600
			g.version = 'test'
			g.status = {'camera': False, 'sql': True, 'storage': False, 'ntp': True}

		self.client = self.app.test_client()

	def tearDown(self):
		self.tmpdir.cleanup()

	def test_validate_smb_settings(self):
		cleaned, errs = self.smb_mod.validate_smb_settings({
			'enabled': True,
			'share': r'\\fileserver.lab.local\Colonizer\\',
			'mountpoint': '/mnt/data',
			'username': 'svc_col',
			'password': '',
			'domain': 'LAB',
			'version': '3.0',
		}, existing_password='kept-secret')
		self.assertEqual(errs, {})
		self.assertEqual(cleaned['share'], '//fileserver.lab.local/Colonizer')
		self.assertEqual(cleaned['password'], 'kept-secret')

		# Invalid share, mountpoint outside /mnt/, newline in password, bad version
		_, errs = self.smb_mod.validate_smb_settings({
			'enabled': True,
			'share': 'not-a-share',
			'mountpoint': '/etc/passwd',
			'username': 'bad\nuser',
			'password': 'bad\rpass',
			'version': '1.0',
		})
		self.assertIn('share', errs)
		self.assertIn('mountpoint', errs)
		self.assertIn('username', errs)
		self.assertIn('password', errs)
		self.assertIn('version', errs)

	def test_ensure_smb_mounted_skips_when_disabled_and_handles_missing_helper(self):
		res = self.smb_mod.ensure_smb_mounted({'enabled': False, 'share': '//srv/share'})
		self.assertTrue(res['ok'])
		self.assertTrue(res.get('skipped'))

		with patch.object(self.smb_mod, 'SMB_HELPER_PATH', '/nonexistent/colonizer-mount-smb'):
			res = self.smb_mod.ensure_smb_mounted({
				'enabled': True,
				'share': '//srv/share',
				'mountpoint': '/mnt/nonexistent-test-mp',
			})
			self.assertFalse(res['ok'])
			self.assertFalse(res['helper_available'])

	def test_admin_smb_routes_audit_redaction_and_rbac(self):
		# Non-admin blocked
		self.is_admin = False
		self.assertEqual(self.client.get('/admin/smb').status_code, 404)
		self.assertEqual(self.client.post('/admin/smb/save', json={'smb': {}}).status_code, 403)
		self.assertEqual(self.client.post('/admin/smb/test', json={'smb': {}}).status_code, 403)
		self.assertEqual(self.client.post('/admin/smb/mount', json={}).status_code, 403)
		self.assertEqual(self.client.post('/admin/smb/umount', json={}).status_code, 403)

		# Admin save + mount (mocked)
		self.is_admin = True
		with patch.object(self.admin_mod, 'mount_smb', return_value={'ok': True, 'message': 'Mounted //srv/share on /mnt/data.'}) as mock_mount:
			resp = self.client.post('/admin/smb/save', json={
				'smb': {
					'enabled': True,
					'share': r'\\srv\share',
					'mountpoint': '/mnt/data',
					'username': 'svc_col',
					'password': 'SuperSecretPassword!',
					'domain': 'LAB',
					'version': '3.0',
				}
			})
			self.assertEqual(resp.status_code, 200)
			data = resp.get_json()
			self.assertTrue(data['ok'])
			self.assertEqual(data['smb']['share'], '//srv/share')
			self.assertTrue(data['smb']['has_password'])
			self.assertNotIn('password', data['smb'])
			mock_mount.assert_called_once()

		# Rendered page must never expose the saved password
		page = self.client.get('/admin/smb')
		self.assertEqual(page.status_code, 200)
		html = page.get_data(as_text=True)
		self.assertIn('//srv/share', html)
		self.assertNotIn('SuperSecretPassword!', html)

		# Audit log must exist and redact the password
		with self.app.app_context():
			logs = self.model_mod.AuditLog.query.all()
			self.assertGreaterEqual(len(logs), 2)
			for entry in logs:
				self.assertNotIn('SuperSecretPassword!', entry.NewValue or '')
				self.assertNotIn('SuperSecretPassword!', entry.OldValue or '')
			pwd_logs = [l for l in logs if l.EntityType == 'Config:smb' and l.FieldName == 'password']
			self.assertEqual(len(pwd_logs), 1)
			self.assertEqual(pwd_logs[0].NewValue, '***')
			mount_logs = [l for l in logs if l.EntityType == 'smb_mount' and l.Action == 'SMB_MOUNT']
			self.assertEqual(len(mount_logs), 1)

		# Test connection & unmount endpoints
		with patch.object(self.admin_mod, 'test_smb_connection', return_value={'ok': True, 'message': 'Connected'}) as mock_test:
			resp = self.client.post('/admin/smb/test', json={'smb': {'share': '//srv/share', 'mountpoint': '/mnt/data', 'username': 'svc_col', 'password': ''}})
			self.assertEqual(resp.status_code, 200)
			self.assertTrue(resp.get_json()['ok'])
			# Blank password should have carried over the saved password
			self.assertEqual(mock_test.call_args[0][0]['password'], 'SuperSecretPassword!')

		with patch.object(self.admin_mod, 'unmount_smb', return_value={'ok': True, 'message': 'Unmounted /mnt/data.'}):
			resp = self.client.post('/admin/smb/umount', json={})
			self.assertEqual(resp.status_code, 200)
			self.assertTrue(resp.get_json()['ok'])


if __name__ == '__main__':
	unittest.main()
