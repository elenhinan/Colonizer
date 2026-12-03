import json
from datetime import datetime, timedelta, timezone
from sqlalchemy import event
from sqlalchemy.orm import deferred, validates
from flask_wtf import FlaskForm
from wtforms import StringField, DateTimeField, DateField, FloatField, IntegerField, validators, HiddenField, FieldList
from webdaemon.database import db
from webdaemon.version import __version__

# using sqlacodegen db_uri

def normalize_colonies_json(value):
	if value is None:
		return None
	if isinstance(value, (bytes, bytearray, memoryview)):
		value = bytes(value).decode('utf-8', errors='replace')
	if not isinstance(value, str) or not value.strip():
		return value
	try:
		parsed = json.loads(value)
	except (ValueError, TypeError):
		return value
	if not isinstance(parsed, list):
		return value
	for item in parsed:
		if isinstance(item, dict) and isinstance(item.get('bbox'), list):
			item['bbox'] = [
				round(float(v), 4) if isinstance(v, (int, float)) and not isinstance(v, bool) else v
				for v in item['bbox']
			]
	return json.dumps(parsed, separators=(',', ':'))


class Settleplate(db.Model):
	__tablename__ = 'SETTLEPLATE'
	ID = db.Column(db.Integer, primary_key=True)
	Username = db.Column(db.Unicode(32))
	ScanDate = db.Column(db.DateTime)
	Barcode = db.Column(db.String(128))
	Lot_no = db.Column(db.String(64))
	Expires = db.Column(db.Date)
	Counts = db.Column(db.Integer)
	Version = db.Column(db.String(32))
	Location = db.Column(db.Unicode(128))
	Batch = db.Column(db.String(128))
	Image = deferred(db.Column(db.LargeBinary)) # deferred so only loaded when accessed, not when queried
	ImageHash = db.Column(db.String(64), nullable=True)
	Colonies = db.Column(db.Text())
	Exported = db.Column(db.Boolean, default=False)

	def __init__(self, **kwargs):
			super(Settleplate, self,).__init__(**kwargs)
			now = datetime.now()
			if now.microsecond >= 500_000:
				now = now + timedelta(seconds=1)
			self.ScanDate = now.replace(microsecond=0)
			self.Exported = False
			self.Version = f"WebApp {__version__}"

	@validates('Colonies')
	def _validate_colonies(self, key, value):
		return normalize_colonies_json(value)

	def __repr__(self):
		return '<Settleplate %r>' % self.ID

class SettleplateForm(FlaskForm):
	Username = StringField('Name', [validators.DataRequired("Please enter study name")])
	ScanDate = DateTimeField('Date')
	Barcode = StringField('Barcode', [validators.DataRequired("Settleplate barcode needed")])
	Lot_no = StringField('Lot number')
	Expires = DateField('Expire Date')
	Counts = IntegerField('Counts')
	Location = StringField('Location', [validators.DataRequired("Location needed")])
	Batch = StringField('Batch', [validators.DataRequired("Batch# needed")])
	Colonies = HiddenField('Colonies')
	Version = StringField('Version', render_kw={'readonly': True})


class AuditLog(db.Model):
	"""Append-only EU GMP Annex 11 audit trail table."""
	__tablename__ = 'AUDIT_LOG'
	ID = db.Column(db.Integer, primary_key=True, autoincrement=True)
	Timestamp = db.Column(db.DateTime, nullable=False, index=True)
	Username = db.Column(db.Unicode(64), nullable=False, index=True)
	Action = db.Column(db.String(32), nullable=False, index=True)
	EntityType = db.Column(db.String(64), nullable=False, index=True)
	EntityID = db.Column(db.String(512), nullable=True, index=True)
	FieldName = db.Column(db.String(128), nullable=True)
	OldValue = db.Column(db.Text, nullable=True)
	NewValue = db.Column(db.Text, nullable=True)
	Reason = db.Column(db.Unicode(512), nullable=True)
	RemoteAddr = db.Column(db.String(64), nullable=True)
	AppVersion = db.Column(db.String(32), nullable=True)

	def __init__(self, **kwargs):
		super(AuditLog, self).__init__(**kwargs)
		if self.Timestamp is None:
			self.Timestamp = datetime.now(timezone.utc).replace(tzinfo=None)
		if self.AppVersion is None:
			self.AppVersion = f"WebApp {__version__}"

	def __repr__(self):
		return f'<AuditLog {self.ID} {self.Action} {self.EntityType}:{self.EntityID}>'


@event.listens_for(AuditLog, 'before_update')
def _prevent_audit_update(mapper, connection, target):
	raise PermissionError("AuditLog entries are immutable and cannot be modified.")


@event.listens_for(AuditLog, 'before_delete')
def _prevent_audit_delete(mapper, connection, target):
	raise PermissionError("AuditLog entries are immutable and cannot be deleted.")


class SettleplateDeleted(db.Model):
	"""Append-only archive of invalidated/deleted settleplate records (preserves original raw images for GxP audit)."""
	__tablename__ = 'SETTLEPLATE_DELETED'
	ArchiveID = db.Column(db.Integer, primary_key=True, autoincrement=True)
	OriginalID = db.Column(db.Integer, nullable=False, index=True)
	Username = db.Column(db.Unicode(32))
	ScanDate = db.Column(db.DateTime)
	Barcode = db.Column(db.String(128))
	Lot_no = db.Column(db.String(64))
	Expires = db.Column(db.Date)
	Counts = db.Column(db.Integer)
	Version = db.Column(db.String(32))
	Location = db.Column(db.Unicode(128))
	Batch = db.Column(db.String(128))
	Image = deferred(db.Column(db.LargeBinary))
	ImageHash = db.Column(db.String(64), nullable=True)
	Colonies = db.Column(db.Text())
	Exported = db.Column(db.Boolean, default=False)
	DeletedAt = db.Column(db.DateTime, nullable=False, index=True)
	DeletedBy = db.Column(db.Unicode(64), nullable=False)
	DeleteReason = db.Column(db.Unicode(512), nullable=False)

	@property
	def ID(self):
		return self.OriginalID

	@property
	def Invalidated(self):
		return True

	def __init__(self, **kwargs):
		super(SettleplateDeleted, self).__init__(**kwargs)
		if self.DeletedAt is None:
			self.DeletedAt = datetime.now(timezone.utc).replace(tzinfo=None)

	def __repr__(self):
		return f'<SettleplateDeleted ArchiveID={self.ArchiveID} OriginalID={self.OriginalID}>'


@event.listens_for(SettleplateDeleted, 'before_update')
def _prevent_archive_update(mapper, connection, target):
	raise PermissionError("SettleplateDeleted archive entries are immutable and cannot be modified.")


@event.listens_for(SettleplateDeleted, 'before_delete')
def _prevent_archive_delete(mapper, connection, target):
	raise PermissionError("SettleplateDeleted archive entries are immutable and cannot be deleted.")


USER_ROLES = ('operator', 'observer', 'admin')


class User(db.Model):
	"""Database user accounts with salted password hashes, RBAC roles, and lockout tracking."""
	__tablename__ = 'USERS'
	ID = db.Column(db.Integer, primary_key=True, autoincrement=True)
	Username = db.Column(db.Unicode(64), unique=True, nullable=False, index=True)
	Role = db.Column(db.String(16), nullable=False, default='operator')
	Enabled = db.Column(db.Boolean, nullable=False, default=True)
	PasswordHash = db.Column(db.String(256), nullable=False)
	PasswordChangedAt = db.Column(db.DateTime, nullable=False)
	MustChangePassword = db.Column(db.Boolean, nullable=False, default=True)
	FailedLoginAttempts = db.Column(db.Integer, nullable=False, default=0)
	LockedUntil = db.Column(db.DateTime, nullable=True)
	CreatedAt = db.Column(db.DateTime, nullable=False)

	def __init__(self, **kwargs):
		super(User, self).__init__(**kwargs)
		now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
		if self.PasswordChangedAt is None:
			self.PasswordChangedAt = now
		if self.CreatedAt is None:
			self.CreatedAt = now
		if self.Enabled is None:
			self.Enabled = True
		if self.MustChangePassword is None:
			self.MustChangePassword = True
		if self.FailedLoginAttempts is None:
			self.FailedLoginAttempts = 0

	def __repr__(self):
		return f'<User {self.Username!r} role={self.Role!r} enabled={self.Enabled}>'
