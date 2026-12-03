from datetime import datetime
from flask import Blueprint, current_app, render_template, request, redirect, url_for, g, abort
from webdaemon.model import Settleplate, SettleplateDeleted, SettleplateForm, AuditLog
from webdaemon.database import db
from webdaemon.audit import record_event, record_field_changes, snapshot_settleplate, archive_and_delete_settleplate
from settings import settings

blueprint = Blueprint("edit",__name__,url_prefix="/settleplate")

@blueprint.route('/<int:settleplate_id>', methods=['GET', 'POST'])
def edit_settleplate(settleplate_id):
	# try to fetch active settleplate, falling back to archived/deleted table for QA review
	sp = Settleplate.query.get(int(settleplate_id))
	is_archived = False
	if sp is None:
		sp = (
			SettleplateDeleted.query
			.filter_by(OriginalID=int(settleplate_id))
			.order_by(SettleplateDeleted.ArchiveID.desc())
			.first()
		)
		if sp is None:
			abort(404)
		is_archived = True

	# do user have access to change/invalidate this?
	# must either be admin, or creator within grace period; archived and observer views are always read-only
	age = (datetime.now()-sp.ScanDate).total_seconds()
	readonly = is_archived or getattr(g, 'isObserver', False) or not (g.isAdmin or (sp.Username == g.username and age < settings['general']['grace_period']))

	# create form
	form = SettleplateForm(obj=sp)

	# validate form if POST
	updated = False
	reason_error = None
	audit_reason = (request.form.get('audit_reason') or '').strip()
	action = request.form.get('send', None)

	if action in ("update", "delete", "invalidate") and not readonly:
		if not audit_reason:
			reason_error = "A reason for change is required for GxP audit compliance."
		elif action == "update":
			if form.validate_on_submit():
				before = snapshot_settleplate(sp)
				form.populate_obj(sp)
				after = snapshot_settleplate(sp)
				try:
					db.session.add(sp)
					entries = record_field_changes(
						action='UPDATE',
						entity_type='Settleplate',
						entity_id=sp.ID,
						old_dict=before,
						new_dict=after,
						reason=audit_reason,
					)
					if not entries:
						record_event(
							action='UPDATE',
							entity_type='Settleplate',
							entity_id=sp.ID,
							reason=audit_reason,
						)
					db.session.commit()
				except Exception as e:
					db.session.rollback()
					current_app.logger.error(f"Failed to update : {sp.ID} error: {str(e)}")
					raise
				else:
					current_app.logger.info(f"User {g.username} edited settleplate : {sp.ID}")
					updated = True
					audit_reason = ''
		elif action in ("delete", "invalidate"):
			current_app.logger.info(f"User {g.username} archiving/invalidating settleplate : {sp.ID}")
			sp_id = sp.ID
			try:
				archive_and_delete_settleplate(sp, reason=audit_reason)
				db.session.commit()
			except Exception as e:
				db.session.rollback()
				current_app.logger.error(f"Failed to invalidate : {sp_id} error: {str(e)}")
				raise
			return redirect(url_for('list.settleplates'))

	audit_entries = (
		AuditLog.query
		.filter_by(EntityType='Settleplate', EntityID=str(sp.ID))
		.order_by(AuditLog.Timestamp.desc(), AuditLog.ID.desc())
		.all()
	)
	has_audit_changes = any(e.Action not in ('CREATE', 'SCAN') for e in audit_entries)

	return render_template(
		'settleplate.html',
		settleplate=sp,
		form=form,
		readonly=readonly,
		is_archived=is_archived,
		updated=updated,
		reason_error=reason_error,
		audit_reason=audit_reason,
		audit_entries=audit_entries,
		has_audit_changes=has_audit_changes,
		hive_settings=settings['hive'],
	)
