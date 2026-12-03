import os
from datetime import datetime, timedelta
#from webdaemon import app
from flask import Blueprint, current_app, render_template, request, session, jsonify, redirect, make_response, g, abort
import hwlayer.client
from webdaemon.model import Settleplate, SettleplateDeleted
from webdaemon.imagetools import *
from webdaemon.audit import safe_record_image_capture
from settings import settings

blueprint = Blueprint("images",__name__,url_prefix="/images")

@blueprint.route('/live', methods=['GET'])
def live():
	if getattr(g, 'isObserver', False):
		abort(403)
	# get parameters
	mode = request.args.get('mode')

	capture_settings = {}
	capture_settings.update(settings['camera']['_default'])

	if mode in settings['camera'].keys():
		capture_settings.update(settings['camera'][mode])

	# request image
	success, image = hwlayer.client.capture_image(capture_settings)

	if success:
		# process image
		image = rotate_image(image, capture_settings)
		if capture_settings['crop_mask']:
			image = mask_image(image, capture_settings)
		if capture_settings['crop_auto'] == 'ring':
			image = autocrop_ring(image, capture_settings)
		elif capture_settings['crop_auto'] == 'rect':
			image = autocrop_rect(image, capture_settings)
		if capture_settings['histogram']:
			image = draw_histogram(image)

		#session['image'] = image
		session['image_jpeg'] = to_jpg(image)
		now = datetime.now()
		if now.microsecond >= 500_000:
			now = now + timedelta(seconds=1)
		session['image_timestamp'] = now.replace(microsecond=0).isoformat()
	else:
		#session['image'] = None
		session['image_jpeg'] = None
		session['image_timestamp'] = None

	# check for valid image_jpeg
	if session['image_jpeg'] is None:
		return redirect("/static/settleplate.svg")
	else:
		resp = make_response(session['image_jpeg'])
		resp.headers.set('Content-Type', 'image/jpeg')
		#resp.headers.set('Content-Disposition', 'inline', capture='.jpg')
		resp.cache_control.no_cache = True
		resp.cache_control.must_revalidate = True
		resp.cache_control.max_age = 5
		resp.last_modified = datetime.fromisoformat(session['image_timestamp'])
		return resp
 
@blueprint.route('/<int:image_id>', methods=['GET'])
def get_image(image_id):
	sp = Settleplate.query.get(int(image_id))
	if sp is None:
		sp = (
			SettleplateDeleted.query
			.filter_by(OriginalID=int(image_id))
			.order_by(SettleplateDeleted.ArchiveID.desc())
			.first()
		)
	if sp is None:
		return redirect("/static/settleplate.svg")
	elif sp.Image is None:
		return redirect("/static/settleplate.svg")
	else:
		img = make_response(sp.Image)
		img.headers.set('Content-Type', 'image/jpg')
		img.headers.set('Content-Disposition', 'attachment', filename=f"{image_id}.jpg")
		return img

@blueprint.route('/save', methods=['POST'])
def save_image():
	if getattr(g, 'isObserver', False):
		abort(403)
	try:
		data = request.get_json()

		params = {
			'user' : g.username,
			'timestamp' : datetime.fromisoformat(session['image_timestamp']).strftime('%Y%m%d_%H%M%S'),
			'batch_id' : data['batch']
		}
		filename = '{user}-{timestamp}-{batch_id}.jpg'.format(**params)
		filepath = os.path.join(settings['general']['savepath'], filename)
		with open(filepath,'wb') as f:
			img_out = session['image_jpeg']
			current_app.logger.info(f'User {g.username} saving image to: {filename} ({len(img_out)/1024} kB)')
			f.write(img_out)
		safe_record_image_capture(
			filepath=filepath,
			image_bytes=img_out,
			batch=data.get('batch'),
			capture_timestamp=session.get('image_timestamp'),
		)
	except Exception as error:
		current_app.logger.error('Failed to write image: %s'%error)
		return jsonify({'saved':False, 'error':str(error)})
	else:
		return jsonify({'saved':True, 'filename':filename})

@blueprint.route('/capture', methods=['get'])
def capture():
	if getattr(g, 'isObserver', False):
		abort(403)
	modes = list(settings['camera'].keys())
	# remove debug settings if not admin
	if not g.isAdmin:
		modes = [m for m in modes if not m.startswith('_')]

	# use this as default setting
	selected = None
	for m in modes:
		if 'default' in settings['camera'][m]:
			selected = m
			break
	return render_template('camera.html', modes=modes, selected=selected)
