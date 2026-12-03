import importlib.util
import os
import shutil
import sys
import tempfile
import types
import unittest
from datetime import timedelta
from flask import Flask, g

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
	sys.path.insert(0, REPO_ROOT)

from settings import settings


def _load_isolated_user_modules(config_path):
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
	auth_mod = _load('webdaemon.auth', 'webdaemon/auth.py')
	_load('webdaemon.ntptools', 'webdaemon/ntptools.py')
	_load('webdaemon.barcodeparser', 'webdaemon/barcodeparser.py')

	status_mod = types.ModuleType('webdaemon.status')
	status_mod.servicemonitor = types.SimpleNamespace(_app=None, check_services=lambda: None)
	sys.modules['webdaemon.status'] = status_mod

	routes_pkg = types.ModuleType('webdaemon.routes')
	routes_pkg.__path__ = [os.path.join(REPO_ROOT, 'webdaemon', 'routes')]
	sys.modules['webdaemon.routes'] = routes_pkg

	admin_mod = _load('webdaemon.routes.admin', 'webdaemon/routes/admin.py')
	users_mod = _load('webdaemon.routes.users', 'webdaemon/routes/users.py')
	register_mod = _load('webdaemon.routes.register', 'webdaemon/routes/register.py')
	list_mod = _load('webdaemon.routes.list', 'webdaemon/routes/list.py')
	edit_mod = _load('webdaemon.routes.edit', 'webdaemon/routes/edit.py')

	return db_mod, model_mod, audit_mod, auth_mod, admin_mod, users_mod, register_mod, list_mod, edit_mod


class UserManagementAndAuthTestCase(unittest.TestCase):

	def setUp(self):
		self.tmpdir = tempfile.TemporaryDirectory()
		self.config_path = os.path.join(self.tmpdir.name, 'default.json')
		shutil.copyfile(os.path.join(REPO_ROOT, 'config', 'default.json'), self.config_path)

		(
			self.db_mod,
			self.model_mod,
			self.audit_mod,
			self.auth_mod,
			self.admin_mod,
			self.users_mod,
			self.register_mod,
			self.list_mod,
			self.edit_mod,
		) = _load_isolated_user_modules(self.config_path)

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
		self.app.register_blueprint(self.users_mod.blueprint)
		self.app.register_blueprint(self.register_mod.blueprint)
		self.app.register_blueprint(self.list_mod.blueprint)
		self.app.register_blueprint(self.edit_mod.blueprint)

		@self.app.route('/', endpoint='index')
		def _index():
			return 'index'

		@self.app.before_request
		def _base_g():
			g.testserver = True
			g.timeout = 3600
			g.version = 'test'
			g.status = {'camera': False, 'sql': True, 'storage': True}

		self.client = self.app.test_client()

	def tearDown(self):
		self.tmpdir.cleanup()

	def _login(self, username, password):
		return self.client.post('/login', data={'username': username, 'password': password})

	def test_breakglass_admin_auto_hashes_plaintext_and_general_save_hashes(self):
		# default.json starts with plaintext "admin"
		self.assertFalse(self.auth_mod.is_password_hash(settings['general']['adminpwd']))

		r = self._login('admin', 'admin')
		self.assertEqual(r.status_code, 302)
		# Auto-upgraded to salted werkzeug hash on login
		self.assertTrue(self.auth_mod.is_password_hash(settings['general']['adminpwd']))

		# Updating adminpwd via /admin/settings/save validates policy and stores hash
		bad = self.client.post('/admin/settings/save', json={
			'general': {**settings['general'], 'adminpwd': 'weak'},
		})
		self.assertEqual(bad.status_code, 400)
		self.assertIn('adminpwd', bad.get_json()['field_errors'])

		good = self.client.post('/admin/settings/save', json={
			'general': {**settings['general'], 'adminpwd': 'StrongPass99'},
		})
		self.assertEqual(good.status_code, 200)
		self.assertEqual(good.get_json()['general']['adminpwd'], '')
		self.assertTrue(self.auth_mod.is_password_hash(settings['general']['adminpwd']))
		self.assertTrue(self.auth_mod.verify_password(settings['general']['adminpwd'], 'StrongPass99'))

	def test_admin_users_crud_and_audit_log(self):
		AuditLog = self.model_mod.AuditLog
		self._login('admin', 'admin')

		r_page = self.client.get('/admin/users')
		self.assertEqual(r_page.status_code, 200)
		self.assertIn(b'User Management', r_page.data)

		# Weak password rejected
		r_weak = self.client.post('/admin/users/create', json={
			'username': 'oper1',
			'role': 'operator',
			'password': 'abc',
			'enabled': True,
		})
		self.assertEqual(r_weak.status_code, 400)
		self.assertIn('password', r_weak.get_json()['field_errors'])

		# Valid user created
		r_create = self.client.post('/admin/users/create', json={
			'username': 'oper1',
			'role': 'operator',
			'password': 'UserPass123',
			'enabled': True,
			'must_change_password': True,
		})
		self.assertEqual(r_create.status_code, 200)
		user_id = r_create.get_json()['user']['id']

		# Update role & disable
		r_upd = self.client.post(f'/admin/users/{user_id}/update', json={
			'role': 'observer',
			'enabled': False,
		})
		self.assertEqual(r_upd.status_code, 200)
		self.assertEqual(r_upd.get_json()['user']['role'], 'observer')
		self.assertFalse(r_upd.get_json()['user']['enabled'])

		# Reset password
		r_rst = self.client.post(f'/admin/users/{user_id}/reset-password', json={
			'password': 'NewTempPass9',
			'must_change_password': True,
		})
		self.assertEqual(r_rst.status_code, 200)

		with self.app.app_context():
			actions = [e.Action for e in AuditLog.query.filter_by(EntityType='User', EntityID='oper1').all()]
			self.assertIn('USER_CREATE', actions)
			self.assertIn('USER_UPDATE', actions)
			self.assertIn('PASSWORD_RESET', actions)

	def test_forced_password_change_expiry_min_age_and_lockout(self):
		User = self.model_mod.User
		db = self.db_mod.db

		with self.app.app_context():
			u = User(
				Username='jdoe',
				Role='operator',
				Enabled=True,
				PasswordHash=self.auth_mod.hash_password('InitPass1'),
				MustChangePassword=True,
			)
			db.session.add(u)
			db.session.commit()

		# Lockout after max_failed_logins (set to 2 for test)
		settings['general']['max_failed_logins'] = 2
		settings['general']['lockout_minutes'] = 10
		self._login('jdoe', 'Wrong1')
		r_lock = self._login('jdoe', 'Wrong2')
		self.assertIn(b'locked', r_lock.data.lower())
		# Even correct password fails while locked
		r_still = self._login('jdoe', 'InitPass1')
		self.assertIn(b'locked', r_still.data.lower())

		# Admin unlocks account
		self._login('admin', 'admin')
		with self.app.app_context():
			uid = User.query.filter_by(Username='jdoe').one().ID
		r_unlock = self.client.post(f'/admin/users/{uid}/unlock', json={})
		self.assertEqual(r_unlock.status_code, 200)
		self.client.get('/logout')

		# Login succeeds but redirects to /change-password because MustChangePassword=True
		r_ok = self._login('jdoe', 'InitPass1')
		self.assertEqual(r_ok.status_code, 302)
		self.assertIn('/change-password', r_ok.headers['Location'])
		# Trying to visit /settleplate/list redirects back to /change-password
		r_blocked = self.client.get('/settleplate/list')
		self.assertEqual(r_blocked.status_code, 302)
		self.assertIn('/change-password', r_blocked.headers['Location'])

		# Change password
		r_chg = self.client.post('/change-password', data={
			'current_password': 'InitPass1',
			'new_password': 'BrandNewPass2',
			'confirm_password': 'BrandNewPass2',
		})
		self.assertEqual(r_chg.status_code, 200)
		self.assertIn(b'Password updated successfully', r_chg.data)

		# Now allowed to access /settleplate/list
		self.assertEqual(self.client.get('/settleplate/list').status_code, 200)

		# Min age blocks immediate second change
		settings['general']['password_min_age_hours'] = 24
		r_too_soon = self.client.post('/change-password', data={
			'current_password': 'BrandNewPass2',
			'new_password': 'AnotherPass3',
			'confirm_password': 'AnotherPass3',
		})
		self.assertIn(b'changed recently', r_too_soon.data)

		# Password expiry forces change again
		with self.app.app_context():
			u = User.query.filter_by(Username='jdoe').one()
			u.PasswordChangedAt = self.auth_mod.utcnow_naive() - timedelta(days=100)
			db.session.commit()
		r_exp = self.client.get('/settleplate/list')
		self.assertEqual(r_exp.status_code, 302)
		self.assertIn('/change-password', r_exp.headers['Location'])

	def test_observer_rbac_is_read_only(self):
		User = self.model_mod.User
		db = self.db_mod.db

		with self.app.app_context():
			u = User(
				Username='obs1',
				Role='observer',
				Enabled=True,
				PasswordHash=self.auth_mod.hash_password('ObsPass123'),
				MustChangePassword=False,
			)
			db.session.add(u)
			db.session.commit()

		self._login('obs1', 'ObsPass123')
		self.assertEqual(self.client.get('/settleplate/list').status_code, 200)
		self.assertEqual(self.client.get('/settleplate/register').status_code, 403)
		self.assertEqual(self.client.get('/admin/users').status_code, 404)
		self.assertEqual(self.client.get('/admin/settings').status_code, 404)


if __name__ == '__main__':
	unittest.main()
