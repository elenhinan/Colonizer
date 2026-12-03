#!/usr/bin/env python3
"""
Copy the last N months of settleplate data from a remote database (read-only)
into a local Docker PostgreSQL database, and generate a local JSON config file.

Only plates whose initial registration (Counts == -1) falls within the last N
months are selected, and ALL entries sharing those barcodes (registrations +
3-day/7-day/etc. scans) are copied so there are no dangling scan records.
"""

import argparse
import calendar
import copy
import hashlib
import json
import os
import re
import secrets
import string
import subprocess
import sys
import time
from datetime import datetime, timedelta

from sqlalchemy import (
	Boolean,
	Column,
	Date,
	DateTime,
	Integer,
	LargeBinary,
	MetaData,
	String,
	Table,
	Text,
	Unicode,
	and_,
	cast,
	create_engine,
	event,
	inspect,
	select,
)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
	sys.path.insert(0, REPO_ROOT)

from settings import Settings

READONLY_FORBIDDEN_RE = re.compile(
	r'^\s*(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|MERGE|GRANT|REVOKE)\b',
	re.IGNORECASE,
)


def subtract_months(dt: datetime, months: int) -> datetime:
	"""Return dt shifted back by the given number of calendar months."""
	total_months = dt.year * 12 + (dt.month - 1) - months
	year, month_zero = divmod(total_months, 12)
	month = month_zero + 1
	day = min(dt.day, calendar.monthrange(year, month)[1])
	return dt.replace(year=year, month=month, day=day)


def generate_password(length: int = 24) -> str:
	alphabet = string.ascii_letters + string.digits
	return ''.join(secrets.choice(alphabet) for _ in range(length))


def resolve_config_path(config_arg: str) -> str:
	candidates = [
		config_arg,
		os.path.join(REPO_ROOT, config_arg),
		os.path.join(REPO_ROOT, 'config', config_arg),
		os.path.join(REPO_ROOT, 'config', f'{config_arg}.json'),
	]
	for path in candidates:
		if os.path.isfile(path):
			return os.path.abspath(path)
	raise FileNotFoundError(f"Could not find config file '{config_arg}' (searched repo root and ./config/).")


def is_postgres_cfg(db_cfg: dict) -> bool:
	db_type = str(db_cfg.get('db_type') or '').strip().lower()
	driver = str(db_cfg.get('driver') or '').strip().lower()
	return db_type in ('postgresql', 'postgres') or driver == 'psycopg2'


def build_readonly_remote_engine(raw_db_cfg: dict, timeout: int = 15):
	"""Create a strictly read-only SQLAlchemy engine for the remote database."""
	helper = Settings()
	resolved = helper._substitute_db_env_vars(raw_db_cfg)

	if is_postgres_cfg(resolved):
		uri = 'postgresql+psycopg2://{user}:{password}@{host}:{port}/{dbname}'.format(**resolved)
		connect_args = {
			'connect_timeout': timeout,
			'options': '-c default_transaction_read_only=on',
		}
	else:
		uri = 'mssql+pyodbc://{user}:{password}@{host}:{port}/{dbname}?driver={driver}'.format(**resolved)
		if 'applicationintent=' not in uri.lower():
			uri += '&ApplicationIntent=ReadOnly'
		connect_args = {'timeout': timeout}

	engine = create_engine(uri, connect_args=connect_args)
	attach_readonly_guard(engine)
	return engine, resolved


def attach_readonly_guard(engine) -> None:
	"""Block any mutating SQL statement from ever being executed on the remote engine."""
	@event.listens_for(engine, 'before_cursor_execute')
	def _enforce_readonly(conn, cursor, statement, parameters, context, executemany):
		if READONLY_FORBIDDEN_RE.match(statement or ''):
			raise PermissionError(f"Refusing to execute write statement on read-only remote DB: {statement[:80]}")


def _run_docker(args: list, capture: bool = True, check: bool = True) -> subprocess.CompletedProcess:
	return subprocess.run(
		['docker'] + args,
		capture_output=capture,
		text=True,
		check=check,
	)


def _wait_for_postgres(container: str, user: str, dbname: str, timeout_s: int = 30) -> None:
	deadline = time.time() + timeout_s
	while time.time() < deadline:
		res = _run_docker(
			['exec', container, 'pg_isready', '-U', user, '-d', dbname],
			capture=True,
			check=False,
		)
		if res.returncode == 0:
			return
		time.sleep(0.5)
	raise TimeoutError(f"PostgreSQL container '{container}' did not become ready within {timeout_s}s.")


def ensure_postgres_container(
	container: str,
	port: int,
	user: str,
	dbname: str,
	image: str,
	output_config_path: str,
	reset: bool = False,
) -> str:
	"""Ensure the local PostgreSQL Docker container is running and return its password."""
	if reset:
		existing = _run_docker(['ps', '-aq', '--filter', f'name=^/{container}$'], check=False).stdout.strip()
		if existing:
			print(f"Removing existing container '{container}' (--reset)...")
			_run_docker(['rm', '-f', container])

	running = _run_docker(['ps', '-q', '--filter', f'name=^/{container}$', '--filter', 'status=running'], check=False).stdout.strip()
	existing = _run_docker(['ps', '-aq', '--filter', f'name=^/{container}$'], check=False).stdout.strip()

	if existing:
		if not running:
			print(f"Starting existing PostgreSQL container '{container}'...")
			_run_docker(['start', container])
		else:
			print(f"Reusing running PostgreSQL container '{container}'.")
		_wait_for_postgres(container, user, dbname)

		if os.path.isfile(output_config_path):
			with open(output_config_path, 'r') as f:
				existing_cfg = json.load(f)
			existing_pw = existing_cfg.get('db', {}).get('password')
			if existing_pw:
				return existing_pw

		raise RuntimeError(
			f"Container '{container}' already exists, but no existing password was found in "
			f"'{output_config_path}'. Pass --reset to recreate the container with a fresh password."
		)

	password = generate_password()
	print(f"Starting new PostgreSQL container '{container}' ({image}) on port {port}...")
	_run_docker([
		'run', '-d',
		'--name', container,
		'-e', f'POSTGRES_USER={user}',
		'-e', f'POSTGRES_PASSWORD={password}',
		'-e', f'POSTGRES_DB={dbname}',
		'-p', f'{port}:5432',
		image,
	])
	_wait_for_postgres(container, user, dbname)
	print(f"PostgreSQL container '{container}' is ready.")
	return password


def write_local_config(source_cfg: dict, output_path: str, host: str, port: int, dbname: str, user: str, password: str, table: str) -> str:
	local_cfg = copy.deepcopy(source_cfg)
	local_cfg['db'] = {
		'db_type': 'postgresql',
		'driver': 'psycopg2',
		'dbname': dbname,
		'host': host,
		'port': port,
		'user': user,
		'password': password,
		'table': table,
	}
	os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
	with open(output_path, 'w') as f:
		json.dump(local_cfg, f, indent=3)
	return os.path.abspath(output_path)


def build_local_schema(local_engine, table_name: str = 'SETTLEPLATE') -> Table:
	"""Create SETTLEPLATE, AUDIT_LOG, and SETTLEPLATE_DELETED tables on the local DB if missing."""
	metadata = MetaData()

	sp_table = Table(
		table_name,
		metadata,
		Column('ID', Integer, primary_key=True, autoincrement=True),
		Column('Username', Unicode(32)),
		Column('ScanDate', DateTime),
		Column('Barcode', String(128)),
		Column('Lot_no', String(64)),
		Column('Expires', Date),
		Column('Counts', Integer),
		Column('Version', String(32)),
		Column('Location', Unicode(128)),
		Column('Batch', String(128)),
		Column('Image', LargeBinary),
		Column('ImageHash', String(64), nullable=True),
		Column('Colonies', Text),
		Column('Exported', Boolean, default=False),
	)

	Table(
		'AUDIT_LOG',
		metadata,
		Column('ID', Integer, primary_key=True, autoincrement=True),
		Column('Timestamp', DateTime, nullable=False, index=True),
		Column('Username', Unicode(64), nullable=False, index=True),
		Column('Action', String(32), nullable=False, index=True),
		Column('EntityType', String(64), nullable=False, index=True),
		Column('EntityID', String(512), nullable=True, index=True),
		Column('FieldName', String(128), nullable=True),
		Column('OldValue', Text, nullable=True),
		Column('NewValue', Text, nullable=True),
		Column('Reason', Unicode(512), nullable=True),
		Column('RemoteAddr', String(64), nullable=True),
		Column('AppVersion', String(32), nullable=True),
	)

	Table(
		'SETTLEPLATE_DELETED',
		metadata,
		Column('ArchiveID', Integer, primary_key=True, autoincrement=True),
		Column('OriginalID', Integer, nullable=False, index=True),
		Column('Username', Unicode(32)),
		Column('ScanDate', DateTime),
		Column('Barcode', String(128)),
		Column('Lot_no', String(64)),
		Column('Expires', Date),
		Column('Counts', Integer),
		Column('Version', String(32)),
		Column('Location', Unicode(128)),
		Column('Batch', String(128)),
		Column('Image', LargeBinary),
		Column('ImageHash', String(64), nullable=True),
		Column('Colonies', Text),
		Column('Exported', Boolean, default=False),
		Column('DeletedAt', DateTime, nullable=False, index=True),
		Column('DeletedBy', Unicode(64), nullable=False),
		Column('DeleteReason', Unicode(512), nullable=False),
	)

	metadata.create_all(local_engine, checkfirst=True)
	return sp_table


def _coerce_bool(val):
	if val is None or isinstance(val, bool):
		return val
	if isinstance(val, (bytes, bytearray, memoryview)):
		return any(b != 0 for b in bytes(val))
	if isinstance(val, int):
		return bool(val)
	if isinstance(val, str):
		return val.strip().lower() in ('1', 'true', 't', 'yes', 'y')
	return bool(val)


def sync_settleplates(
	remote_engine,
	local_engine,
	table_name: str = 'SETTLEPLATE',
	months: int = 12,
	dry_run: bool = False,
	batch_size: int = 200,
	now: datetime = None,
) -> dict:
	"""
	Copy registrations (Counts == -1) from the last `months` months and ALL rows
	sharing those Barcodes from remote_engine (read-only) to local_engine.
	"""
	cutoff = subtract_months(now or datetime.now(), months)
	remote_meta = MetaData()
	remote_table = Table(table_name, remote_meta, autoload_with=remote_engine)
	remote_cols = {c.name for c in remote_table.columns}

	local_table = build_local_schema(local_engine, table_name=table_name)
	copy_columns = [
		'Username', 'ScanDate', 'Barcode', 'Lot_no', 'Expires',
		'Counts', 'Version', 'Location', 'Batch', 'Image',
		'ImageHash', 'Colonies', 'Exported',
	]
	available_remote_cols = [c for c in copy_columns if c in remote_cols]

	barcode_col = cast(remote_table.c.Barcode, String(128))

	with remote_engine.connect() as rconn:
		reg_stmt = (
			select(barcode_col)
			.where(and_(remote_table.c.Counts == -1, remote_table.c.ScanDate >= cutoff))
			.distinct()
		)
		barcodes = [row[0] for row in rconn.execute(reg_stmt).fetchall() if row[0]]

	stats = {
		'cutoff': cutoff.isoformat(),
		'registrations_found': len(barcodes),
		'rows_fetched': 0,
		'rows_copied': 0,
		'rows_skipped': 0,
	}

	if not barcodes:
		return stats

	select_cols = [remote_table.c[c] for c in available_remote_cols]
	order_cols = [remote_table.c.ScanDate.asc()]
	if 'ID' in remote_cols:
		order_cols.append(remote_table.c.ID.asc())

	dt_tol = timedelta(seconds=1)

	for start in range(0, len(barcodes), batch_size):
		chunk = barcodes[start:start + batch_size]
		with remote_engine.connect() as rconn:
			stmt = select(*select_cols).where(barcode_col.in_(chunk)).order_by(*order_cols)
			rows = rconn.execute(stmt).mappings().all()

		stats['rows_fetched'] += len(rows)
		if dry_run:
			continue

		to_insert = []
		with local_engine.begin() as lconn:
			for row in rows:
				barcode = row.get('Barcode')
				scan_date = row.get('ScanDate')
				counts = row.get('Counts')

				if barcode is not None and scan_date is not None and counts is not None:
					exists_stmt = select(local_table.c.ID).where(and_(
						local_table.c.Barcode == barcode,
						local_table.c.Counts == counts,
						local_table.c.ScanDate >= scan_date - dt_tol,
						local_table.c.ScanDate <= scan_date + dt_tol,
					)).limit(1)
					if lconn.execute(exists_stmt).first() is not None:
						stats['rows_skipped'] += 1
						continue

				record = {}
				for col in available_remote_cols:
					val = row.get(col)
					if col == 'Colonies' and isinstance(val, (bytes, bytearray, memoryview)):
						val = bytes(val).decode('utf-8', errors='replace')
					elif col == 'Image' and isinstance(val, memoryview):
						val = val.tobytes()
					elif col == 'Exported':
						val = _coerce_bool(val)
					elif col == 'Expires' and isinstance(val, datetime):
						val = val.date()
					record[col] = val

				if not record.get('ImageHash'):
					record['ImageHash'] = hashlib.sha256(record['Image']).hexdigest() if record.get('Image') else None

				to_insert.append(record)

			if to_insert:
				lconn.execute(local_table.insert(), to_insert)
				stats['rows_copied'] += len(to_insert)

	return stats


def parse_args(argv=None):
	parser = argparse.ArgumentParser(
		description='Copy the last N months of settleplate registrations and all linked scans to a local Docker PostgreSQL DB.'
	)
	parser.add_argument('config', help='Source config file (e.g. testing.json or config/testing.json)')
	parser.add_argument('-n', '--months', type=int, default=12, help='Number of months of registrations to copy (default: 12)')
	parser.add_argument('-o', '--output', default=os.path.join('config', 'local.json'), help='Output config JSON path (default: config/local.json)')
	parser.add_argument('--container', default='colonizer-postgres', help='Docker container name (default: colonizer-postgres)')
	parser.add_argument('--port', type=int, default=5432, help='Local PostgreSQL host port (default: 5432)')
	parser.add_argument('--dbname', default='colonizer', help='Local PostgreSQL database name (default: colonizer)')
	parser.add_argument('--user', default='colonizer', help='Local PostgreSQL username (default: colonizer)')
	parser.add_argument('--image', default='postgres:16-alpine', help='PostgreSQL Docker image (default: postgres:16-alpine)')
	parser.add_argument('--reset', action='store_true', help='Remove and recreate the PostgreSQL container from scratch')
	parser.add_argument('--dry-run', action='store_true', help='Query remote DB and report counts without copying data')
	return parser.parse_args(argv)


def main(argv=None):
	args = parse_args(argv)
	src_path = resolve_config_path(args.config)
	out_path = args.output if os.path.isabs(args.output) else os.path.join(REPO_ROOT, args.output)

	with open(src_path, 'r') as f:
		source_cfg = json.load(f)

	raw_db_cfg = source_cfg.get('db')
	if not isinstance(raw_db_cfg, dict):
		raise ValueError(f"No 'db' section found in {src_path}")

	table_name = raw_db_cfg.get('table', 'SETTLEPLATE')
	print(f"Source config: {src_path}")
	print(f"Connecting read-only to remote database (table: {table_name})...")
	remote_engine, _ = build_readonly_remote_engine(raw_db_cfg)

	local_engine = None
	try:
		password = ensure_postgres_container(
			container=args.container,
			port=args.port,
			user=args.user,
			dbname=args.dbname,
			image=args.image,
			output_config_path=out_path,
			reset=args.reset,
		)

		written_cfg = write_local_config(
			source_cfg=source_cfg,
			output_path=out_path,
			host='localhost',
			port=args.port,
			dbname=args.dbname,
			user=args.user,
			password=password,
			table=table_name,
		)
		print(f"Wrote local config to: {written_cfg}")

		local_uri = f"postgresql+psycopg2://{args.user}:{password}@localhost:{args.port}/{args.dbname}"
		local_engine = create_engine(local_uri, connect_args={'connect_timeout': 10})

		print(f"Syncing plates registered in the last {args.months} month(s)...")
		stats = sync_settleplates(
			remote_engine=remote_engine,
			local_engine=local_engine,
			table_name=table_name,
			months=args.months,
			dry_run=args.dry_run,
		)
		print(
			f"Done (cutoff {stats['cutoff']}): "
			f"{stats['registrations_found']} registrations found, "
			f"{stats['rows_fetched']} total linked rows fetched, "
			f"{stats['rows_copied']} copied, "
			f"{stats['rows_skipped']} skipped (already present)."
		)
	finally:
		remote_engine.dispose()
		if local_engine is not None:
			local_engine.dispose()


if __name__ == '__main__':
	main()
