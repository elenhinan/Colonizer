import importlib.util
import os
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time
import types
import unittest
from flask import Flask, g

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
	sys.path.insert(0, REPO_ROOT)

from settings import settings


def _load_isolated_ntp_modules(config_path):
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
	ntp_mod = _load('webdaemon.ntptools', 'webdaemon/ntptools.py')
	_load('webdaemon.barcodeparser', 'webdaemon/barcodeparser.py')

	status_mod = types.ModuleType('webdaemon.status')
	status_mod.servicemonitor = types.SimpleNamespace(_app=None, check_services=lambda: None)
	sys.modules['webdaemon.status'] = status_mod

	routes_pkg = types.ModuleType('webdaemon.routes')
	routes_pkg.__path__ = [os.path.join(REPO_ROOT, 'webdaemon', 'routes')]
	sys.modules['webdaemon.routes'] = routes_pkg

	admin_mod = _load('webdaemon.routes.admin', 'webdaemon/routes/admin.py')
	return db_mod, model_mod, ntp_mod, admin_mod


class NtpSettingsTestCase(unittest.TestCase):

	def setUp(self):
		self.tmpdir = tempfile.TemporaryDirectory()
		self.config_path = os.path.join(self.tmpdir.name, 'default.json')
		shutil.copyfile(os.path.join(REPO_ROOT, 'config', 'default.json'), self.config_path)

		self.db_mod, self.model_mod, self.ntp_mod, self.admin_mod = _load_isolated_ntp_modules(self.config_path)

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
			g.status = {'camera': False, 'sql': True, 'storage': True, 'ntp': True}

		self.client = self.app.test_client()

	def tearDown(self):
		self.tmpdir.cleanup()

	def test_validate_ntp_settings(self):
		cleaned, errs = self.ntp_mod.validate_ntp_settings('ntp.example.com', '1234')
		self.assertEqual(errs, {})
		self.assertEqual(cleaned, {'host': 'ntp.example.com', 'port': 1234})

		# Reject shell injection and bad ports
		_, errs = self.ntp_mod.validate_ntp_settings('pool.ntp.org; rm -rf /', 123)
		self.assertIn('host', errs)
		_, errs = self.ntp_mod.validate_ntp_settings('pool.ntp.org', 70000)
		self.assertIn('port', errs)

	def test_sntp_udp_probe_against_local_mock_server(self):
		srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
		srv.bind(('127.0.0.1', 0))
		srv.settimeout(2.0)
		port = srv.getsockname()[1]

		def _serve_once():
			try:
				_, addr = srv.recvfrom(1024)
				now_ntp = int(time.time()) + self.ntp_mod.NTP_DELTA
				resp = struct.pack('!BBBb11I', 0x1c, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, now_ntp, 0)
				srv.sendto(resp, addr)
			finally:
				srv.close()

		t = threading.Thread(target=_serve_once, daemon=True)
		t.start()

		res = self.ntp_mod.test_ntp_server('127.0.0.1', port, timeout=2.0)
		t.join(timeout=2.0)
		self.assertTrue(res['ok'], res)
		self.assertEqual(res['stratum'], 2)
		self.assertIn('UTC', res['server_time_utc'])
		self.assertLess(abs(res['offset_ms']), 2000)

	def test_apply_ntp_to_host_missing_helper_is_non_fatal(self):
		res = self.ntp_mod.apply_ntp_to_host('pool.ntp.org', 123, helper_path='/nonexistent/colonizer-set-ntp')
		self.assertFalse(res['applied'])
		self.assertIn('not installed', res['message'])

	def test_admin_ntp_routes_and_audit_log(self):
		AuditLog = self.model_mod.AuditLog

		r_get = self.client.get('/admin/ntp')
		self.assertEqual(r_get.status_code, 200)
		self.assertIn(b'Time / NTP Settings', r_get.data)
		self.assertIn(b'status_ntp', r_get.data)

		r_bad = self.client.post('/admin/ntp/save', json={'ntp': {'host': 'bad host!', 'port': 0}})
		self.assertEqual(r_bad.status_code, 400)
		fe = r_bad.get_json()['field_errors']
		self.assertIn('host', fe)
		self.assertIn('port', fe)

		r_ok = self.client.post('/admin/ntp/save', json={'ntp': {'host': 'time.example.org', 'port': 1123}})
		self.assertEqual(r_ok.status_code, 200)
		data = r_ok.get_json()
		self.assertTrue(data['ok'])
		self.assertEqual(data['ntp'], {'host': 'time.example.org', 'port': 1123})
		self.assertEqual(settings['ntp']['host'], 'time.example.org')
		self.assertEqual(settings['ntp']['port'], 1123)

		with self.app.app_context():
			logs = AuditLog.query.filter_by(EntityType='Config:ntp').all()
			fields = {l.FieldName: (l.OldValue, l.NewValue) for l in logs}
			self.assertEqual(fields['host'], ('pool.ntp.org', 'time.example.org'))
			self.assertEqual(fields['port'], ('123', '1123'))

		self.is_admin = False
		self.assertEqual(self.client.get('/admin/ntp').status_code, 404)
		self.assertEqual(self.client.post('/admin/ntp/save', json={}).status_code, 403)


if __name__ == '__main__':
	unittest.main()
