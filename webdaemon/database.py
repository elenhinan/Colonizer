from threading import Thread
import time
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import create_engine, inspect, text
from settings import settings

db = SQLAlchemy()

def is_postgres(sql_info: dict) -> bool:
	db_type = str(sql_info.get('db_type') or '').strip().lower()
	driver = str(sql_info.get('driver') or '').strip().lower()
	return db_type in ('postgresql', 'postgres') or driver == 'psycopg2'

def build_db_uri(sql_info: dict) -> str:
	if is_postgres(sql_info):
		return 'postgresql+psycopg2://{user}:{password}@{host}:{port}/{dbname}'.format(**sql_info)
	return 'mssql+pyodbc://{user}:{password}@{host}:{port}/{dbname}?driver={driver}'.format(**sql_info)

def build_connect_args(sql_info: dict, timeout: int = 5) -> dict:
	if is_postgres(sql_info):
		return {'connect_timeout': timeout}
	return {'timeout': timeout}

def test_db_connection(sql_info: dict, timeout: int = 5) -> dict:
	resolved = settings._substitute_db_env_vars(sql_info)
	start = time.perf_counter()
	engine = None
	try:
		uri = build_db_uri(resolved)
		engine = create_engine(uri, connect_args=build_connect_args(resolved, timeout=timeout))
		with engine.connect() as conn:
			conn.execute(text('SELECT 1'))
			server_version = None
			try:
				ver_sql = 'SELECT version()' if is_postgres(resolved) else 'SELECT @@VERSION'
				ver_row = conn.execute(text(ver_sql)).scalar()
				if ver_row:
					server_version = str(ver_row).splitlines()[0].strip()
			except Exception:
				pass

			table = (resolved.get('table') or '').strip()
			table_exists = None
			if table:
				try:
					table_exists = inspect(conn).has_table(table)
				except Exception:
					table_exists = None

		latency_ms = round((time.perf_counter() - start) * 1000)
		return {
			'ok': True,
			'latency_ms': latency_ms,
			'server_version': server_version,
			'table': table,
			'table_exists': table_exists,
		}
	except Exception as e:
		latency_ms = round((time.perf_counter() - start) * 1000)
		return {
			'ok': False,
			'latency_ms': latency_ms,
			'error': str(e),
		}
	finally:
		if engine is not None:
			engine.dispose()

def init_database(app):
	global db
	app.logger.info('Connecting to SQL database...')
	sql_info = settings._substitute_db_env_vars(settings['db'])
	#if (sql_info['driver'] == "SQLITE"):
	#   app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///{filepath}'.format(**sql_info)
	app.config['SQLALCHEMY_DATABASE_URI'] = build_db_uri(sql_info)
	app.config.setdefault('SQLALCHEMY_ENGINE_OPTIONS', {})
	app.config['SQLALCHEMY_ENGINE_OPTIONS']['connect_args'] = build_connect_args(sql_info, timeout=5)
	try:
		db.init_app(app)
	except:
		app.logger.error("Could not initialize database")

def reconnect_database(app):
	global db
	app.logger.info('Reconnecting to SQL database with updated settings...')
	sql_info = settings._substitute_db_env_vars(settings['db'])
	new_uri = build_db_uri(sql_info)
	app.config['SQLALCHEMY_DATABASE_URI'] = new_uri
	app.config.setdefault('SQLALCHEMY_ENGINE_OPTIONS', {})
	app.config['SQLALCHEMY_ENGINE_OPTIONS']['connect_args'] = build_connect_args(sql_info, timeout=5)

	with app.app_context():
		db.session.remove()

	if 'sqlalchemy' not in app.extensions:
		db.init_app(app)
	else:
		engines = db._app_engines.setdefault(app, {})
		for engine in engines.values():
			engine.dispose()
		engines.clear()

		options = db._engine_options.copy()
		options.update(app.config['SQLALCHEMY_ENGINE_OPTIONS'])
		options['url'] = new_uri
		echo = app.config.get('SQLALCHEMY_ECHO', False)
		options.setdefault('echo', echo)
		options.setdefault('echo_pool', echo)
		db._apply_driver_defaults(options, app)
		engines[None] = db._make_engine(None, options, app)

	create_database(app)

def create_database(app):
	from webdaemon.model import Settleplate, AuditLog, SettleplateDeleted, User

	def _create():
		try:
			with app.app_context():
				db.create_all()
		except Exception as e:
			app.logger.warning(f"Could not connect to SQL database during startup: {e}")

	Thread(target=_create, daemon=True).start()

def create_database_cmd():
	from webdaemon.model import Settleplate
	from sqlalchemy.dialects import mssql
	from sqlalchemy.schema import CreateTable
	return CreateTable(Settleplate.__table__).compile(dialect=mssql.dialect())
