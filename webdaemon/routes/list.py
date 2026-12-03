from datetime import datetime, timedelta, date
from flask import Blueprint, current_app, render_template, request, g
from webdaemon.model import Settleplate, SettleplateDeleted
from webdaemon.database import db
from webdaemon.audit import archive_and_delete_settleplate

blueprint = Blueprint("list",__name__,url_prefix="/settleplate")


def _apply_list_filters(query, model_cls, date_from, date_to, batch):
	try:
		a = date(*map(int, date_from.split('-')))
		b = date(*map(int, date_to.split('-')))
		query = query.filter(
			model_cls.ScanDate >= datetime(a.year, a.month, a.day),
			model_cls.ScanDate <= datetime(b.year, b.month, b.day, 23, 59, 59)
		)
	except Exception:
		query = query.filter(
			model_cls.ScanDate >= datetime.today() - timedelta(days=7)
		)
	if batch != "":
		query = query.filter(model_cls.Batch.contains(batch))
	return query


@blueprint.route('/list', methods=['GET', 'POST'])
def settleplates():
	reason_error = None
	audit_reason = ''
	if request.method == 'POST' and g.isAdmin:
		selected = request.form.getlist("selected")
		audit_reason = (request.form.get('audit_reason') or '').strip()
		if selected:
			if not audit_reason:
				reason_error = "A reason for invalidation is required for GxP audit compliance."
			else:
				try:
					for settleplate_id in selected:
						settleplate = Settleplate.query.get(int(settleplate_id))
						if settleplate is not None:
							archive_and_delete_settleplate(settleplate, reason=audit_reason)
					db.session.commit()
				except Exception as e:
					db.session.rollback()
					current_app.logger.error('Failed to invalidate in DB: %s'%str(e))
					raise
				else:
					current_app.logger.info(f"User {g.username} invalidated settleplates : {selected}")
					audit_reason = ''

	# define search from request data
	date_from = request.args.get('from', (date.today() - timedelta(days=7)).isoformat(), str)
	date_to = request.args.get('to', (date.today()).isoformat(), str)
	batch = request.args.get('batch', "", str)
	show_invalidated = g.isAdmin and request.args.get('show_invalidated') in ('1', 'true', 'on')

	query = _apply_list_filters(Settleplate.query, Settleplate, date_from, date_to, batch)
	results = query.order_by(Settleplate.ScanDate.desc()).all()

	if show_invalidated:
		arch_query = _apply_list_filters(SettleplateDeleted.query, SettleplateDeleted, date_from, date_to, batch)
		archived = arch_query.order_by(SettleplateDeleted.ScanDate.desc()).all()
		results = sorted(results + archived, key=lambda sp: sp.ScanDate or datetime.min, reverse=True)

	return render_template(
		'list.html',
		settleplates=results,
		date_from=date_from,
		date_to=date_to,
		batch=batch,
		show_invalidated=show_invalidated,
		reason_error=reason_error,
		audit_reason=audit_reason,
	)
