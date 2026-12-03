from datetime import datetime
from flask import Blueprint, current_app, render_template, request, redirect, session, url_for, g
from webdaemon.database import db
from webdaemon.model import User, USER_ROLES
from webdaemon.audit import safe_record_auth_event, record_event
from webdaemon.auth import (
	authenticate_user,
	can_change_password_now,
	get_password_policy,
	hash_password,
	is_password_expired,
	utcnow_naive,
	validate_password_policy,
	verify_password,
)

blueprint = Blueprint("users", __name__)


@blueprint.before_app_request
def login_check():
	session.modified = True

	g.username = session.get('user')
	g.role = session.get('role')
	g.isDbUser = bool(g.username and g.username != 'admin')

	# Refresh role & enabled status for DB users so disable/role changes take effect immediately
	if g.isDbUser:
		try:
			db_user = User.query.filter_by(Username=g.username).first()
			if db_user is None or not db_user.Enabled:
				session.clear()
				g.username = None
				g.role = None
				g.isDbUser = False
			else:
				g.role = db_user.Role if db_user.Role in USER_ROLES else 'observer'
				session['role'] = g.role
				if is_password_expired(db_user):
					session['must_change_password'] = True
		except Exception:
			pass
	elif g.username == 'admin':
		g.role = 'admin'

	g.isAdmin = (g.role == 'admin')
	g.isObserver = (g.role == 'observer')

	if request.path.startswith('/status'):
		return

	if g.username is None and request.endpoint not in ['users.login', 'users.logout', 'static']:
		session['login_redirect'] = request.url
		return redirect(url_for('users.login'))

	if (
		g.username is not None
		and session.get('must_change_password')
		and request.endpoint not in ['users.change_password', 'users.logout', 'static']
	):
		return redirect(url_for('users.change_password'))


@blueprint.route('/login', methods=['GET', 'POST'])
def login():
	error = ''

	if g.username is not None:
		if session.get('must_change_password'):
			return redirect(url_for('users.change_password'))
		return redirect(url_for('index'))

	if request.method == 'POST':
		username = (request.form.get('username') or '').strip()
		if username.startswith('user:'):
			username = username[5:].strip()
		password = request.form.get('password') or ''

		valid, role, must_change, error = authenticate_user(username, password)
		if valid:
			session['user'] = username
			session['role'] = role
			session['must_change_password'] = must_change
			session['user_time'] = datetime.now()
			current_app.logger.info(f"User {username} ({role}) logged in")
			safe_record_auth_event('LOGIN', username)
			if must_change:
				return redirect(url_for('users.change_password'))
			next_page = session.get('login_redirect', None)
			if next_page is None:
				return redirect(url_for('index'))
			session['login_redirect'] = None
			return redirect(next_page)
		else:
			current_app.logger.warning(f"Failed login for user {username}: {error}")
			safe_record_auth_event('LOGIN_FAILED', username or 'anonymous', reason=error)
			session['user'] = None
			session['role'] = None
			session['must_change_password'] = False

	return render_template('login.html', error=error)


@blueprint.route('/change-password', methods=['GET', 'POST'])
def change_password():
	if not g.isDbUser:
		return redirect(url_for('index'))

	user = User.query.filter_by(Username=g.username).first()
	if user is None:
		return redirect(url_for('users.logout'))

	forced = bool(session.get('must_change_password') or is_password_expired(user))
	policy = get_password_policy()
	error = ''
	success = ''

	if request.method == 'POST':
		current_pwd = request.form.get('current_password') or ''
		new_pwd = request.form.get('new_password') or ''
		confirm_pwd = request.form.get('confirm_password') or ''

		allowed, wait_err = can_change_password_now(user)
		if not allowed:
			error = wait_err
		elif not verify_password(user.PasswordHash, current_pwd):
			error = 'Current password is incorrect.'
		elif new_pwd != confirm_pwd:
			error = 'New password and confirmation do not match.'
		elif verify_password(user.PasswordHash, new_pwd):
			error = 'New password must be different from your current password.'
		else:
			ok, policy_err = validate_password_policy(new_pwd)
			if not ok:
				error = policy_err
			else:
				user.PasswordHash = hash_password(new_pwd)
				user.PasswordChangedAt = utcnow_naive()
				user.MustChangePassword = False
				db.session.add(user)
				record_event(
					action='PASSWORD_CHANGE',
					entity_type='User',
					entity_id=user.Username,
					field_name='PasswordHash',
					old_value='***',
					new_value='***',
					reason='Forced password change' if forced else 'User self-service password change',
					username=user.Username,
				)
				db.session.commit()
				session['must_change_password'] = False
				forced = False
				success = 'Password updated successfully.'

	return render_template(
		'change_password.html',
		forced=forced,
		policy=policy,
		error=error,
		success=success,
	)


@blueprint.route('/logout', methods=['GET'])
def logout():
	prev_user = session.get('user')
	if prev_user:
		safe_record_auth_event('LOGOUT', prev_user)
	session.clear()
	return redirect(url_for('users.login'))
