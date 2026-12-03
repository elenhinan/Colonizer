from datetime import datetime, timedelta, timezone
from werkzeug.security import check_password_hash, generate_password_hash
from settings import settings
from webdaemon.database import db
from webdaemon.model import User, USER_ROLES


def utcnow_naive() -> datetime:
	return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def is_password_hash(value: str) -> bool:
	if not isinstance(value, str):
		return False
	return value.startswith(('scrypt:', 'pbkdf2:'))


def hash_password(password: str) -> str:
	return generate_password_hash(password)


def verify_password(stored: str, candidate: str) -> bool:
	if not stored or not isinstance(candidate, str):
		return False
	if is_password_hash(stored):
		return check_password_hash(stored, candidate)
	# Legacy plaintext fallback (e.g., unmigrated adminpwd in config JSON)
	return stored == candidate


def get_password_policy() -> dict:
	general = settings._data.get('general', {})
	return {
		'min_length': int(general.get('password_min_length', 8)),
		'require_complexity': bool(general.get('password_require_complexity', True)),
		'max_age_days': int(general.get('password_max_age_days', 90)),
		'min_age_hours': int(general.get('password_min_age_hours', 0)),
		'max_failed_logins': int(general.get('max_failed_logins', 5)),
		'lockout_minutes': int(general.get('lockout_minutes', 15)),
	}


def validate_password_policy(password: str):
	policy = get_password_policy()
	if not isinstance(password, str) or len(password) < policy['min_length']:
		return False, f"Password must be at least {policy['min_length']} characters long."
	if policy['require_complexity']:
		has_upper = any(c.isupper() for c in password)
		has_lower = any(c.islower() for c in password)
		has_digit = any(c.isdigit() for c in password)
		if not (has_upper and has_lower and has_digit):
			return False, "Password must contain at least one uppercase letter, one lowercase letter, and one digit."
	return True, ''


def validate_username(username: str):
	if not isinstance(username, str):
		return False, 'Username must be text.'
	username = username.strip()
	if not username:
		return False, 'Username is required.'
	if username.lower() == 'admin':
		return False, "Username 'admin' is reserved for the local configuration admin account."
	if any(c.isspace() for c in username):
		return False, 'Username cannot contain whitespace.'
	general = settings._data.get('general', {})
	user_min = int(general.get('user_min', 4))
	user_max = int(general.get('user_max', 8))
	if not (user_min <= len(username) <= user_max):
		return False, f'Username must be between {user_min} and {user_max} characters.'
	return True, ''


def is_user_locked(user: User) -> bool:
	return user.LockedUntil is not None and user.LockedUntil > utcnow_naive()


def is_password_expired(user: User) -> bool:
	if user.MustChangePassword:
		return True
	policy = get_password_policy()
	max_days = policy['max_age_days']
	if max_days > 0 and user.PasswordChangedAt is not None:
		age = utcnow_naive() - user.PasswordChangedAt
		if age >= timedelta(days=max_days):
			return True
	return False


def can_change_password_now(user: User):
	if is_password_expired(user):
		return True, ''
	policy = get_password_policy()
	min_hours = policy['min_age_hours']
	if min_hours > 0 and user.PasswordChangedAt is not None:
		elapsed = utcnow_naive() - user.PasswordChangedAt
		if elapsed < timedelta(hours=min_hours):
			remaining = timedelta(hours=min_hours) - elapsed
			mins = max(1, int(remaining.total_seconds() // 60))
			return False, f'Password was changed recently. Please wait {mins} minute(s) before changing it again.'
	return True, ''


def authenticate_user(username: str, password: str):
	"""
	Authenticate either the break-glass 'admin' (from JSON config) or a DB User.
	Returns (ok: bool, role: str|None, must_change_password: bool, error: str).
	"""
	username = (username or '').strip()
	password = password or ''

	if not username:
		return False, None, False, 'Username is required.'

	# Break-glass local admin from config JSON
	if username == 'admin':
		stored_admin = settings['general'].get('adminpwd', '')
		if verify_password(stored_admin, password):
			# Auto-upgrade legacy plaintext adminpwd to a salted hash on successful login
			if stored_admin and not is_password_hash(stored_admin):
				try:
					general = dict(settings['general'])
					general['adminpwd'] = hash_password(password)
					settings['general'] = general
					settings.save()
				except Exception:
					pass
			return True, 'admin', False, ''
		return False, None, False, 'Invalid username or password.'

	# Database user lookup
	try:
		user = User.query.filter_by(Username=username).first()
	except Exception:
		return False, None, False, 'Database unavailable. Only break-glass admin login is available.'

	if user is None:
		return False, None, False, 'Invalid username or password.'

	if not user.Enabled:
		return False, None, False, 'Account is disabled. Contact an administrator.'

	if is_user_locked(user):
		remaining = max(1, int((user.LockedUntil - utcnow_naive()).total_seconds() // 60) + 1)
		return False, None, False, f'Account is temporarily locked. Try again in {remaining} minute(s).'

	if not verify_password(user.PasswordHash, password):
		policy = get_password_policy()
		user.FailedLoginAttempts = (user.FailedLoginAttempts or 0) + 1
		max_attempts = policy['max_failed_logins']
		if max_attempts > 0 and user.FailedLoginAttempts >= max_attempts:
			user.LockedUntil = utcnow_naive() + timedelta(minutes=policy['lockout_minutes'])
			db.session.add(user)
			db.session.commit()
			return False, None, False, f'Too many failed attempts. Account locked for {policy["lockout_minutes"]} minute(s).'
		db.session.add(user)
		db.session.commit()
		return False, None, False, 'Invalid username or password.'

	# Successful login: reset lockout counters
	if user.FailedLoginAttempts or user.LockedUntil is not None:
		user.FailedLoginAttempts = 0
		user.LockedUntil = None
		db.session.add(user)
		db.session.commit()

	role = user.Role if user.Role in USER_ROLES else 'observer'
	must_change = is_password_expired(user)
	return True, role, must_change, ''
