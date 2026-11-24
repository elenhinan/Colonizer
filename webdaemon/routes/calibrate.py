import os
from datetime import datetime
from flask import Blueprint, current_app, render_template, request, session, jsonify, redirect, make_response, g
import hwlayer.client
from math import floor, ceil
from webdaemon.model import Settleplate
from webdaemon.imagetools import *
from webdaemon.camtools import *
from settings import settings

blueprint = Blueprint("calibrate",__name__,url_prefix="/calibrate")

@blueprint.route('/crop', methods=['GET'])
def calibrate_crop():
	# get parameters from settings
	capture_settings = get_capture_settings()

	# overwrite with new settings from post
	capture_settings["cam_crop"] = None					# disable cropping to get the full frame
	capture_settings["cam_hflip"] = False				
	capture_settings["cam_vflip"] = True
	capture_settings["cam_rotation"] = "cw"
	capture_settings["cam_exposure"] = 10000
	capture_settings["cam_gain"] = 1
	capture_settings["led_ring"] = [255,128,64]

	# request image
	success, image = get_auto_exposed(capture_settings)

	if not success:
		return jsonify({"error": "Failed to capture image"}), 500
	
	# get image size
	h,w = image.shape[0:2]
	ref = min(h, w)

	# process image
	outer_x, outer_y, outer_r, image = find_circle(image, inward=True, line_color=(0, 255, 255))

	# calculate crop rectangle based on outer circle
	crop_x = int(max(0, outer_x*ref - outer_r*ref))
	crop_y = int(max(0, outer_y*ref - outer_r*ref))
	crop_w = int(min(w, outer_x*ref + outer_r*ref) - crop_x)
	crop_h = int(min(h, outer_y*ref + outer_r*ref) - crop_y)
	# align crop to 8 pixel stride
	crop_x = int(floor(crop_x / 8) * 8)
	crop_y = int(floor(crop_y / 8) * 8)
	crop_w = int(ceil(crop_w / 8) * 8)
	crop_h = int(ceil(crop_h / 8) * 8)
	# store crop rectangle in session
	if 'capture_settings' not in session:
		session['capture_settings'] = {}
	if '_default' not in session['capture_settings']:
		session['capture_settings']['_default'] = {}
	session['capture_settings']['_default']['cam_crop'] = [crop_x, crop_y, crop_w, crop_h]	

	image = draw_circle(image, outer_x, outer_y, outer_r, color=(255,0,0))
	image = draw_rectangle(image, crop_x/ref, crop_y/ref, crop_w/ref, crop_h/ref)

	return image_response(image)

@blueprint.route('/mask', methods=['GET'])
def calibrate_mask():
	# get parameters
	mode = request.args.get('mode', None)
	capture_settings = get_capture_settings(mode)

	# take image with auto exposure
	success, image = get_auto_exposed(capture_settings)

	if not success:
		return jsonify({"error": "Failed to capture image"}), 500
	
	# process image
	crop_mask_cx, crop_mask_cy, crop_mask_cr, image = find_circle(image, inward=False, line_color=(0, 255, 255), min_radius=0.25)

	image = draw_circle(image, crop_mask_cx, crop_mask_cy, crop_mask_cr, color=(255,0,0))

	# store mask parameters in session
	if 'capture_settings' not in session:
		session['capture_settings'] = {}
	if mode not in session['capture_settings']:
		session['capture_settings'][mode] = {}
	session['capture_settings'][mode]['crop_mask_cx'] = crop_mask_cx
	session['capture_settings'][mode]['crop_mask_cy'] = crop_mask_cy
	session['capture_settings'][mode]['crop_mask_cr'] = crop_mask_cr
			
	return image_response(image)

# get max exposure without overexposure
@blueprint.route('/exposure', methods=['GET'])
def camera_exposure():
	# get parameters from settings
	mode = request.args.get('mode', None)
	capture_settings = get_capture_settings(mode)

	# request image
	success, image = get_auto_exposed(capture_settings, fine_tune=True)

	# get image size
	h,w = image.shape[0:2]
	ref = min(h, w)

	if not success:
		return jsonify({"error": "Failed to capture image"}), 500

	# store exposure in session
	if 'capture_settings' not in session:
		session['capture_settings'] = {}
	if mode not in session['capture_settings']:
		session['capture_settings'][mode] = {}
	session['capture_settings'][mode]["cam_exposure"] = capture_settings["cam_exposure"]

	mask = gen_mask()

# calibrate white balance
@blueprint.route('/whitebalance', methods=['GET'])
def camera_whitebalance():
	# get parameters from settings
	mode = request.args.get('mode', None)
	capture_settings = get_capture_settings(mode)

	# request image
	success, image = get_auto_exposed(capture_settings, fine_tune=True, max_exposure=0.8)

	if not success:
		return jsonify({"error": "Failed to capture image"}), 500

	# compute white balance gains
	result = compute_white_balance_and_gamma(image, lower_threshold=20, upper_threshold=240)
	wb_red = round(result["linear_gains"]["R"] * capture_settings["cam_wb"][0], 2)
	wb_blue = round(result["linear_gains"]["B"] * capture_settings["cam_wb"][1], 2)

	# store white balance in session
	if 'capture_settings' not in session:
		session['capture_settings'] = {}
	if mode not in session['capture_settings']:
		session['capture_settings']['_default'] = {}
	session['capture_settings']['_default']["cam_wb"] = [wb_red, wb_blue]

	return jsonify({"cam_wb": [wb_red, wb_blue]})

@blueprint.route('/', methods=['get'])
def calibration_wizard():
	if 'capture_settings' not in session:
		session['capture_settings'] = {}
	return render_template('calibrate.html')

@blueprint.route('/data', methods=['get'])
def get_calibration_data():
	mode = request.args.get('mode', None)
	return jsonify(get_capture_settings(mode))

def get_auto_exposed(settings, mask=None, max_attempts=5, fine_tune=False, percentile=99.8, max_exposure=0.95):
	# request image and adjust exposure if overexposed
	for i in range(max_attempts):
		success, image = hwlayer.client.capture_image(settings)
		# image = mask_image(image, settings) if mask is None else mask_image(image, mask)
		if not success:
			return jsonify({
      		"error": "Could not capture image",
      		"message": "Something went wrong on our end."
   		}), 500
		elif is_overexposed(image, percentile=percentile, threshold=max_exposure):
			current_app.logger.warning(f"Captured image is overexposed, retrying ({i+1}/3)")
			settings["cam_exposure"] //= 4  # reduce exposure by 75%
		else:
			break
	if fine_tune:
		exposure_factor = get_exposure_factor(image, percentile=percentile, target_max=max_exposure)
		settings["cam_exposure"] = int(settings["cam_exposure"] * exposure_factor)
		success, image = hwlayer.client.capture_image(settings)

	return success, image

def get_capture_settings(mode=None):
	# get default camera settings
	capture_settings = settings['camera']['_default']
	# apply temporary overrides from session if available
	capture_settings.update(session.get('capture_settings', {}).get("_default", {}))
	if mode:
		# apply mode-specific overrides from settings and session if available
		capture_settings.update(settings['camera'].get(mode, {}))
		capture_settings.update(session.get('capture_settings', {}).get(mode, {}))
	return capture_settings

def image_response(image):
	image_jpg = to_jpg(image)
	resp = make_response(image_jpg)
	resp.headers.set('Content-Type', 'image/jpeg')
	resp.cache_control.no_cache = True
	resp.cache_control.must_revalidate = True
	resp.cache_control.max_age = 5
	resp.last_modified = datetime.now()
	return resp