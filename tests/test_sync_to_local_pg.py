import hashlib
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

from sqlalchemy import create_engine, select, text

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
	sys.path.insert(0, REPO_ROOT)

from scripts.sync_to_local_pg import (
	attach_readonly_guard,
	build_local_schema,
	load_dotenv_file,
	parse_args,
	subtract_months,
	sync_settleplates,
	write_local_config,
)

_db_spec = importlib.util.spec_from_file_location('webdaemon_database_isolated', os.path.join(REPO_ROOT, 'webdaemon', 'database.py'))
_db_mod = importlib.util.module_from_spec(_db_spec)
_db_spec.loader.exec_module(_db_mod)
build_connect_args = _db_mod.build_connect_args
build_db_uri = _db_mod.build_db_uri
is_postgres = _db_mod.is_postgres


class SyncToLocalPgTestCase(unittest.TestCase):

	def test_database_uri_and_connect_args(self):
		pg_cfg = {
			'db_type': 'postgresql',
			'driver': 'psycopg2',
			'user': 'colonizer',
			'password': 'secret',
			'host': 'localhost',
			'port': 5432,
			'dbname': 'colonizer',
		}
		self.assertTrue(is_postgres(pg_cfg))
		self.assertEqual(build_db_uri(pg_cfg), 'postgresql+psycopg2://colonizer:secret@localhost:5432/colonizer')
		self.assertEqual(build_connect_args(pg_cfg, timeout=7), {'connect_timeout': 7})

		ms_cfg = {
			'db_type': 'mssql',
			'driver': 'ODBC Driver 18 for SQL Server',
			'user': 'sa',
			'password': 'pw',
			'host': 'sqlbox',
			'port': 1433,
			'dbname': 'settleplate',
		}
		self.assertFalse(is_postgres(ms_cfg))
		self.assertIn('mssql+pyodbc://sa:pw@sqlbox:1433/settleplate?driver=', build_db_uri(ms_cfg))
		self.assertEqual(build_connect_args(ms_cfg, timeout=5), {'timeout': 5})

	def test_subtract_months_clamps_month_end(self):
		self.assertEqual(subtract_months(datetime(2026, 3, 31, 12, 0), 1), datetime(2026, 2, 28, 12, 0))
		self.assertEqual(subtract_months(datetime(2026, 12, 3, 12, 0), 12), datetime(2025, 12, 3, 12, 0))

	def test_readonly_guard_blocks_writes(self):
		engine = create_engine('sqlite:///:memory:')
		build_local_schema(engine)
		attach_readonly_guard(engine)

		with engine.connect() as conn:
			# SELECT is allowed
			self.assertEqual(conn.execute(text('SELECT 1')).scalar(), 1)
			# Mutating statements are blocked
			with self.assertRaises(PermissionError):
				conn.execute(text("DELETE FROM SETTLEPLATE"))
			with self.assertRaises(PermissionError):
				conn.execute(text("INSERT INTO SETTLEPLATE (Barcode) VALUES ('x')"))
		engine.dispose()

	def test_sync_copies_recent_registrations_and_all_scans_without_dangling(self):
		remote = create_engine('sqlite:///:memory:')
		local = create_engine('sqlite:///:memory:')
		remote_sp = build_local_schema(remote)

		now = datetime(2026, 12, 3, 12, 0, 0)
		recent_reg_date = now - timedelta(days=30)
		old_reg_date = now - timedelta(days=400)  # older than 12 months
		sample_img = b'\xff\xd8\xff\xe0test-jpeg-bytes'
		expected_hash = hashlib.sha256(sample_img).hexdigest()

		with remote.begin() as conn:
			conn.execute(remote_sp.insert(), [
				# Recent plate: registration + 3-day scan + 7-day scan (all 3 should be copied)
				{'Username': 'u1', 'ScanDate': recent_reg_date, 'Barcode': 'SERIAL_RECENT', 'Counts': -1, 'Batch': 'B1', 'Location': 'L1', 'Image': None, 'Colonies': None},
				{'Username': 'u2', 'ScanDate': recent_reg_date + timedelta(days=3), 'Barcode': 'SERIAL_RECENT', 'Counts': 2, 'Batch': 'B1', 'Location': 'L1', 'Image': sample_img, 'Colonies': '[]'},
				{'Username': 'u2', 'ScanDate': recent_reg_date + timedelta(days=7), 'Barcode': 'SERIAL_RECENT', 'Counts': 5, 'Batch': 'B1', 'Location': 'L1', 'Image': None, 'Colonies': None},
				# Old plate: registration > 12 months ago, scan inside 12 months (NEITHER should be copied -> no dangling scan)
				{'Username': 'u1', 'ScanDate': old_reg_date, 'Barcode': 'SERIAL_OLD', 'Counts': -1, 'Batch': 'B0', 'Location': 'L1', 'Image': None, 'Colonies': None},
				{'Username': 'u2', 'ScanDate': now - timedelta(days=10), 'Barcode': 'SERIAL_OLD', 'Counts': 9, 'Batch': 'B0', 'Location': 'L1', 'Image': None, 'Colonies': None},
				# Orphan scan with no registration at all (must NOT be copied)
				{'Username': 'u2', 'ScanDate': now - timedelta(days=5), 'Barcode': 'SERIAL_ORPHAN', 'Counts': 3, 'Batch': 'B2', 'Location': 'L2', 'Image': None, 'Colonies': None},
			])

		# Attach read-only guard before syncing
		attach_readonly_guard(remote)

		stats1 = sync_settleplates(remote, local, months=12, now=now)
		self.assertEqual(stats1['registrations_found'], 1)
		self.assertEqual(stats1['rows_fetched'], 3)
		self.assertEqual(stats1['rows_copied'], 3)
		self.assertEqual(stats1['rows_skipped'], 0)

		local_sp = build_local_schema(local)
		with local.connect() as conn:
			rows = conn.execute(select(local_sp.c.Barcode, local_sp.c.Counts, local_sp.c.ImageHash).order_by(local_sp.c.ScanDate.asc())).all()
			self.assertEqual([(r[0], r[1]) for r in rows], [
				('SERIAL_RECENT', -1),
				('SERIAL_RECENT', 2),
				('SERIAL_RECENT', 5),
			])
			self.assertEqual(rows[1][2], expected_hash)

		# Re-running skips already-copied rows (idempotent)
		stats2 = sync_settleplates(remote, local, months=12, now=now)
		self.assertEqual(stats2['rows_copied'], 0)
		self.assertEqual(stats2['rows_skipped'], 3)

		remote.dispose()
		local.dispose()

	def test_write_local_config_preserves_other_sections(self):
		with tempfile.TemporaryDirectory() as td:
			out_path = os.path.join(td, 'local.json')
			source = {
				'db': {'driver': 'ODBC', 'host': 'remote', 'port': 1433, 'dbname': 'prod', 'user': 'sa', 'password': 'old', 'table': 'SETTLEPLATE'},
				'general': {'timeout': 3600},
				'regex': {'batch': ['^B\\d+$']},
			}
			written = write_local_config(source, out_path, 'localhost', 5432, 'colonizer', 'colonizer', 'randpw123', 'SETTLEPLATE')
			with open(written, 'r') as f:
				saved = json.load(f)
			self.assertEqual(saved['general'], {'timeout': 3600})
			self.assertEqual(saved['regex'], {'batch': ['^B\\d+$']})
			self.assertEqual(saved['db']['db_type'], 'postgresql')
			self.assertEqual(saved['db']['host'], 'localhost')
			self.assertEqual(saved['db']['port'], 5432)
			self.assertEqual(saved['db']['user'], 'colonizer')
			self.assertEqual(saved['db']['password'], 'randpw123')

	def test_load_dotenv_and_compose_defaults(self):
		with tempfile.TemporaryDirectory() as td:
			env_file = os.path.join(td, '.env')
			with open(env_file, 'w', encoding='utf-8') as f:
				f.write("# comment\nDB_NAME=col_dev\nDB_USER=devuser\nDB_PASSWORD='secret 123'\nDB_PORT=5433\n")
			parsed = load_dotenv_file(env_file)
			self.assertEqual(parsed['DB_NAME'], 'col_dev')
			self.assertEqual(parsed['DB_USER'], 'devuser')
			self.assertEqual(parsed['DB_PASSWORD'], 'secret 123')
			self.assertEqual(parsed['DB_PORT'], '5433')

			args = parse_args(['testing.json'], env_defaults=parsed)
			self.assertEqual(args.profile, 'local-db')
			self.assertEqual(args.container, 'colonizer-postgres')
			self.assertEqual(args.dbname, 'col_dev')
			self.assertEqual(args.user, 'devuser')
			self.assertEqual(args.password, 'secret 123')
			self.assertEqual(args.port, 5433)


if __name__ == '__main__':
	unittest.main()
