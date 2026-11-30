#!/usr/bin/env python3
"""Verification suite for calibration algorithms, wizard routes, and settings backup."""

import base64
import copy
import importlib.util
import json
import os
import sys
import tempfile
import types
from datetime import date

import cv2
import numpy as np
from flask import Flask, g

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), '..'))
IMAGES_DIR = os.path.join(REPO_ROOT, 'tests', 'images')
sys.path.insert(0, REPO_ROOT)

# Provide package stubs so importing submodules in tests does not trigger
# webdaemon/__init__.py (SQL/Redis/ZMQ) or hwlayer hardware imports.
if 'webdaemon' not in sys.modules:
	webdaemon_pkg = types.ModuleType('webdaemon')
	webdaemon_pkg.__path__ = [os.path.join(REPO_ROOT, 'webdaemon')]
	sys.modules['webdaemon'] = webdaemon_pkg

if 'hwlayer' not in sys.modules:
	hwlayer_pkg = types.ModuleType('hwlayer')
	hwlayer_pkg.__path__ = [os.path.join(REPO_ROOT, 'hwlayer')]
	sys.modules['hwlayer'] = hwlayer_pkg

from settings import Settings, settings  # noqa: E402
from webdaemon.camtools import (  # noqa: E402
	analyze_diffuser,
	analyze_settleplate_agar,
	analyze_white_paper,
	compute_crop_from_ring,
	estimate_next_exposure,
)
from webdaemon.imagetools import draw_circle, draw_rectangle, rotate_image  # noqa: E402


def _load_real_exposure_series(folder: str, exposures: list):
	"""Load real camera images keyed by exposure time (us)."""
	series = {}
	for exp in exposures:
		path = os.path.join(IMAGES_DIR, folder, f'{exp}.jpeg')
		img = cv2.imread(path)
		assert img is not None, f'Missing test image: {path}'
		series[exp] = img
	return series


def _interpolate_exposure_image(series: dict, target_exp: int) -> np.ndarray:
	"""Blend or scale adjacent real reference photos for continuous closed-loop simulation."""
	exps = sorted(series.keys())
	if target_exp in series:
		return series[target_exp].copy()
	if target_exp < exps[0]:
		scale = float(target_exp) / float(exps[0])
		# Approximate gamma-encoded scaling from lowest real capture
		lin = np.power(series[exps[0]].astype(np.float64) / 255.0, 2.2) * scale
		return np.clip(np.power(np.clip(lin, 0.0, 1.0), 1.0 / 2.2) * 255.0, 0, 255).astype(np.uint8)
	if target_exp > exps[-1]:
		scale = float(target_exp) / float(exps[-1])
		lin = np.power(series[exps[-1]].astype(np.float64) / 255.0, 2.2) * scale
		return np.clip(np.power(np.clip(lin, 0.0, 1.0), 1.0 / 2.2) * 255.0, 0, 255).astype(np.uint8)
	for lo, hi in zip(exps[:-1], exps[1:]):
		if lo <= target_exp <= hi:
			alpha = (np.log(target_exp) - np.log(lo)) / (np.log(hi) - np.log(lo))
			blended = (1.0 - alpha) * series[lo].astype(np.float64) + alpha * series[hi].astype(np.float64)
			return np.clip(blended, 0, 255).astype(np.uint8)
	raise RuntimeError('Unreachable interpolation state')


def test_step1_crop_from_ring():
	img_rot = cv2.imread(os.path.join(IMAGES_DIR, 'uncropped_ring', '12500.jpeg'))
	raw = cv2.rotate(img_rot, cv2.ROTATE_90_COUNTERCLOCKWISE)
	vis = raw.copy()
	res = compute_crop_from_ring(raw, rotation='cw', min_radius=0.2, vis_image=vis)
	assert res['cam_crop'] == [696, 0, 3040, 3040], f"Unexpected cam_crop: {res['cam_crop']}"
	assert abs(res['crop_mask_cx'] - 0.490) < 0.015, res
	assert abs(res['crop_mask_cy'] - 0.500) < 0.015, res
	assert abs(res['crop_mask_cr'] - 0.532) < 0.02, res
	print(f'1. Step 1 compute_crop_from_ring PASSED: {res}')
	return res


def test_step2_diffuser(cam_crop):
	x0, y0, cw, ch = cam_crop
	for exp in [12500, 25000]:
		img_rot = cv2.imread(os.path.join(IMAGES_DIR, 'uncropped_ring_diffuser', f'{exp}.jpeg'))
		raw = cv2.rotate(img_rot, cv2.ROTATE_90_COUNTERCLOCKWISE)
		cx0 = min(x0, raw.shape[1] - cw)
		cropped = cv2.rotate(raw[y0:y0 + ch, cx0:cx0 + cw], cv2.ROTATE_90_CLOCKWISE)
		vis = cropped.copy()
		res = analyze_diffuser(cropped, current_wb=[2.4, 2.4], vis_image=vis)
		assert abs(res['crop_mask_cx'] - 0.489) < 0.015, res
		assert abs(res['crop_mask_cy'] - 0.500) < 0.015, res
		assert abs(res['crop_mask_cr'] - 0.430) < 0.015, res
		assert res['pixel_count'] > 100000, res
		assert 2.0 <= res['cam_wb'][0] <= 3.0 and 2.0 <= res['cam_wb'][1] <= 3.0, res
		print(f'2. Step 2 analyze_diffuser (exp={exp}) PASSED: {res}')
	return res['crop_mask_cr']


def test_step3_settleplate(diffuser_cr):
	series = _load_real_exposure_series('uncropped_settleplate', [25000, 50000, 100000, 200000])
	brightnesses = []
	for exp, img in series.items():
		res = analyze_settleplate_agar(img, max_radius=diffuser_cr)
		assert abs(res['agar_cr'] - 0.372) < 0.015, f'exp={exp} agar_cr={res["agar_cr"]}'
		brightnesses.append(res['brightness'])
	assert brightnesses == sorted(brightnesses), f'Expected monotonic brightness: {brightnesses}'

	# Closed-loop exposure convergence to 0.25 from multiple starting exposures
	for start_exp in [25000, 50000, 200000]:
		exp = start_exp
		prev_sample = None
		for _ in range(5):
			sim_img = _interpolate_exposure_image(series, exp)
			res = analyze_settleplate_agar(sim_img, max_radius=diffuser_cr)
			if abs(res['brightness'] - 0.25) <= 0.015:
				break
			next_exp = estimate_next_exposure(
				exp, res['brightness'], 0.25,
				saturation_pct=res['saturation_pct'], prev_sample=prev_sample,
			)
			if res['saturation_pct'] < 5.0 and res['brightness'] < 0.97:
				prev_sample = (exp, res['brightness'])
			exp = next_exp
		assert abs(res['brightness'] - 0.25) <= 0.015, f'Start {start_exp} failed to converge: {res}'
		print(f'3. Step 3 settleplate convergence (start={start_exp}) PASSED: exp={exp}, b={res["brightness"]}')


def test_step4_white_paper(step1_cr):
	series = _load_real_exposure_series('cropped_top', [12500, 25000, 50000, 100000, 200000])

	for exp, img in series.items():
		res = analyze_white_paper(img, current_wb=[2.4, 2.4], max_radius=step1_cr)
		_, _, rw, rh, ang = res['rect']
		if exp <= 100000:
			assert abs(rw - 0.456) < 0.02 and abs(rh - 0.470) < 0.02, res
			assert abs(ang - (-30.95)) < 1.5, res
		else:
			assert res['saturation_pct'] > 50.0, res
		if exp == 50000:
			assert abs(res['brightness'] - 0.90) <= 0.02, res
			assert res['wb_valid'] is True, res
		elif exp >= 100000:
			assert res['wb_valid'] is False, f'Expected saturated wb_valid=False at exp={exp}'

	# Closed-loop exposure convergence to 0.90 starting from 12500 (dark) and 200000 (saturated)
	for start_exp in [12500, 200000]:
		exp = start_exp
		prev_sample = None
		for _ in range(6):
			sim_img = _interpolate_exposure_image(series, exp)
			res = analyze_white_paper(sim_img, current_wb=[2.4, 2.4], max_radius=step1_cr)
			if abs(res['brightness'] - 0.90) <= 0.015 and res['saturation_pct'] < 5.0:
				break
			next_exp = estimate_next_exposure(
				exp, res['brightness'], 0.90,
				saturation_pct=res['saturation_pct'], prev_sample=prev_sample,
			)
			if res['saturation_pct'] < 5.0 and res['brightness'] < 0.97:
				prev_sample = (exp, res['brightness'])
			exp = next_exp
		assert abs(res['brightness'] - 0.90) <= 0.015, f'Start {start_exp} failed to converge: {res}'
		_, _, rw, rh, ang = res['rect']
		assert abs(rw - 0.456) < 0.02 and abs(rh - 0.470) < 0.02 and abs(ang - (-30.95)) < 1.5, res
		print(f'4. Step 4 white paper convergence (start={start_exp}) PASSED: exp={exp}, b={res["brightness"]}, rect={res["rect"]}')


def test_settings_save_and_backup():
	with tempfile.TemporaryDirectory() as td:
		cfg_path = os.path.join(td, 'testing.json')
		with open(os.path.join(REPO_ROOT, 'config', 'testing.json'), 'r') as src:
			original = json.load(src)
		with open(cfg_path, 'w') as dst:
			json.dump(original, dst, indent=3)

		s = Settings()
		s.set_path(cfg_path)
		assert s.load()
		try:
			cam = copy.deepcopy(s['camera'])
			cam['_default']['cam_crop'] = [696, 0, 3040, 3040]
			s['camera'] = cam
			backup_path = s.save()
			expected_backup = os.path.join(td, 'backup', f'testing_{date.today().isoformat()}.json')
			assert os.path.realpath(backup_path) == os.path.realpath(expected_backup)
			assert os.path.isfile(backup_path)

			with open(cfg_path, 'r') as f1, open(backup_path, 'r') as f2:
				d1 = json.load(f1)
				d2 = json.load(f2)
			assert d1 == d2
			assert d1['camera']['_default']['cam_crop'] == [696, 0, 3040, 3040]
			assert d1['db'] == original['db']
		finally:
			s._observer.stop()
			s._observer.join()
	print('5. Settings.save() and dated backup PASSED')


def _apply_wb_simulation(img: np.ndarray, cur_wb: list, ref_wb=(2.4, 2.4)) -> np.ndarray:
	"""Simulate white-balance gain shift relative to ref_wb for multi-iteration WB convergence tests."""
	r_scale = cur_wb[0] / ref_wb[0]
	b_scale = cur_wb[1] / ref_wb[1]
	out = img.astype(np.float64)
	out[:, :, 0] *= b_scale
	out[:, :, 2] *= r_scale
	return np.clip(out, 0, 255).astype(np.uint8)


def test_flask_wizard_routes():
	# Set up temporary copy of testing.json for global settings singleton
	with tempfile.TemporaryDirectory() as td:
		cfg_path = os.path.join(td, 'testing.json')
		with open(os.path.join(REPO_ROOT, 'config', 'testing.json'), 'r') as src:
			original_cfg = json.load(src)
		with open(cfg_path, 'w') as dst:
			json.dump(original_cfg, dst, indent=3)

		# Save and restore global settings state around test
		prev_filepath = getattr(settings, '_filepath', None)
		settings.set_path(cfg_path)
		assert settings.load()

		try:
			ring_series = _load_real_exposure_series('uncropped_ring', [12500, 25000, 50000])
			diff_series = _load_real_exposure_series('uncropped_ring_diffuser', [12500, 25000, 50000, 100000])
			sp_series = _load_real_exposure_series('uncropped_settleplate', [25000, 50000, 100000, 200000])
			top_series = _load_real_exposure_series('cropped_top', [12500, 25000, 50000, 100000, 200000])

			wizard_phase = {'mode': 'crop'}

			def fake_capture(cs):
				exp = int(cs.get('cam_exposure', 50000))
				wb = cs.get('cam_wb', [2.4, 2.4])
				rot = cs.get('cam_rotation', 'none')
				crop = cs.get('cam_crop')

				def unrotate(im):
					if rot == 'cw':
						return cv2.rotate(im, cv2.ROTATE_90_COUNTERCLOCKWISE)
					if rot == 'ccw':
						return cv2.rotate(im, cv2.ROTATE_90_CLOCKWISE)
					if rot == '180':
						return cv2.rotate(im, cv2.ROTATE_180)
					return im

				phase = wizard_phase['mode']
				if phase == 'crop':
					return True, unrotate(_interpolate_exposure_image(ring_series, exp))
				if phase == 'diffuser':
					raw = unrotate(_interpolate_exposure_image(diff_series, exp))
					if crop is not None:
						x0, y0, cw, ch = crop
						x0 = min(x0, raw.shape[1] - cw)
						raw = raw[y0:y0 + ch, x0:x0 + cw]
					# Inject synthetic slight WB offset relative to [2.4, 2.4] to exercise convergence
					return True, _apply_wb_simulation(raw, wb, ref_wb=(2.4, 2.4))
				if phase == 'settleplate':
					raw = unrotate(_interpolate_exposure_image(sp_series, exp))
					return True, _apply_wb_simulation(raw, wb, ref_wb=(2.4, 2.4))
				if phase == 'plate':
					raw = unrotate(_interpolate_exposure_image(top_series, exp))
					return True, _apply_wb_simulation(raw, wb, ref_wb=(2.4, 2.4))
				return False, 'Unknown mock phase'

			hw_client_mod = types.ModuleType('hwlayer.client')
			hw_client_mod.capture_image = fake_capture
			sys.modules['hwlayer'].client = hw_client_mod
			sys.modules['hwlayer.client'] = hw_client_mod

			# Import calibrate module cleanly under our stubbed packages
			spec = importlib.util.spec_from_file_location(
				'webdaemon.routes.calibrate',
				os.path.join(REPO_ROOT, 'webdaemon', 'routes', 'calibrate.py'),
			)
			cal_mod = importlib.util.module_from_spec(spec)
			sys.modules['webdaemon.routes.calibrate'] = cal_mod
			spec.loader.exec_module(cal_mod)

			app = Flask(
				'test_cal',
				template_folder=os.path.join(REPO_ROOT, 'webdaemon', 'templates'),
				static_folder=os.path.join(REPO_ROOT, 'webdaemon', 'static'),
			)
			app.secret_key = 'test-secret'
			app.register_blueprint(cal_mod.blueprint)

			@app.before_request
			def inject_globals():
				g.testserver = True
				g.timeout = 3600
				g.version = 'test'
				g.isAdmin = True
				g.username = 'admin'
				g.status = {'camera': True, 'sql': True, 'storage': True}

			client = app.test_client()

			# Wizard HTML page renders cleanly
			r_page = client.get('/calibrate/')
			assert r_page.status_code == 200
			assert b'Step 1: Sensor Crop' in r_page.data
			assert b'/static/js/calibrate.js' in r_page.data
			assert b'photo-panel' in r_page.data
			assert b'review-panel' in r_page.data
			assert b'cal-review-table' in r_page.data

			def decode_jpeg_uri(uri: str) -> np.ndarray:
				assert uri.startswith('data:image/jpeg;base64,')
				raw_jpg = base64.b64decode(uri.split(',', 1)[1])
				arr = cv2.imdecode(np.frombuffer(raw_jpg, np.uint8), cv2.IMREAD_COLOR)
				assert arr is not None and arr.size > 0
				return arr

			def assert_histogram_box(arr: np.ndarray, expected: bool):
				ah, aw = arr.shape[:2]
				bw = int(min(ah, aw) * 0.2)
				bh = int(bw / 2)
				margin = int(bw * 0.05)
				roi = arr[margin:margin + bh, aw - margin - bw:aw - margin]
				# draw_histogram adds 0.3 * 255 white tint to the upper-right box
				p10 = float(np.percentile(roi, 10))
				if expected:
					assert p10 >= 65.0, f'Expected histogram box in upper-right corner, p10={p10}'
				else:
					assert p10 < 30.0, f'Unexpected bright box in Step 1 upper-right corner, p10={p10}'

			# Step 1: /calibrate/crop
			wizard_phase['mode'] = 'crop'
			r1 = client.post('/calibrate/crop')
			assert r1.status_code == 200, r1.get_data(as_text=True)
			d1 = r1.get_json()
			assert d1['ok'] and d1['section'] == '_default'
			assert d1['settings']['cam_crop'] == [696, 0, 3040, 3040]
			assert_histogram_box(decode_jpeg_uri(d1['image']), expected=False)

			# Step 2: /calibrate/diffuser
			wizard_phase['mode'] = 'diffuser'
			r2 = client.post('/calibrate/diffuser')
			assert r2.status_code == 200, r2.get_data(as_text=True)
			d2 = r2.get_json()
			assert d2['ok'] and d2['section'] == 'settleplate'
			assert abs(d2['settings']['crop_mask_cr'] - 0.430) < 0.015
			assert_histogram_box(decode_jpeg_uri(d2['image']), expected=True)

			# Step 3: /calibrate/settleplate
			wizard_phase['mode'] = 'settleplate'
			r3 = client.post('/calibrate/settleplate', json={'target_brightness': 0.25})
			assert r3.status_code == 200, r3.get_data(as_text=True)
			d3 = r3.get_json()
			assert d3['ok'] and d3['section'] == 'settleplate'
			assert abs(d3['metrics']['agar_brightness_pct'] - 25.0) <= 2.0
			assert 'crop_mask_cr' in d3['settings'] and 'cam_exposure' in d3['settings']
			assert_histogram_box(decode_jpeg_uri(d3['image']), expected=True)

			# Step 4: /calibrate/plate
			wizard_phase['mode'] = 'plate'
			r4 = client.post('/calibrate/plate', json={'target_brightness': 0.90})
			assert r4.status_code == 200, r4.get_data(as_text=True)
			d4 = r4.get_json()
			assert d4['ok'] and d4['section'] == 'plate'
			assert abs(d4['metrics']['paper_brightness_pct'] - 90.0) <= 2.0
			assert_histogram_box(decode_jpeg_uri(d4['image']), expected=True)

			# Check pending & old data before save — file on disk must NOT be modified yet!
			with open(cfg_path, 'r') as f:
				before_save = json.load(f)
			assert before_save == original_cfg, 'Config modified before /calibrate/save!'

			r_data = client.get('/calibrate/data')
			assert r_data.status_code == 200
			data_payload = r_data.get_json()
			pending = data_payload['pending']
			old = data_payload['old']
			old_explicit = data_payload['old_explicit']
			assert '_default' in pending and 'settleplate' in pending and 'plate' in pending
			assert old['_default'] == original_cfg['camera']['_default']
			assert old['settleplate'] == {**original_cfg['camera']['_default'], **original_cfg['camera']['settleplate']}
			assert old['plate'] == {**original_cfg['camera']['_default'], **original_cfg['camera']['plate']}
			assert set(old_explicit['plate']) == set(original_cfg['camera']['plate'].keys())
			assert 'cam_gain' in old['plate'] and 'cam_gain' not in old_explicit['plate']

			# Step 5: /calibrate/save
			r5 = client.post('/calibrate/save')
			assert r5.status_code == 200, r5.get_data(as_text=True)
			d5 = r5.get_json()
			assert d5['ok']
			expected_bkp = f'testing_{date.today().isoformat()}.json'
			assert d5['backup_file'] == expected_bkp

			with open(cfg_path, 'r') as f:
				after_save = json.load(f)
			with open(os.path.join(td, 'backup', expected_bkp), 'r') as f:
				backup_cfg = json.load(f)
			assert after_save == backup_cfg
			assert after_save['camera']['_default']['cam_crop'] == [696, 0, 3040, 3040]
			assert after_save['camera']['settleplate']['cam_exposure'] == d3['settings']['cam_exposure']
			assert after_save['camera']['plate']['cam_exposure'] == d4['settings']['cam_exposure']
			# Unrelated keys preserved
			assert after_save['camera']['settleplate']['crop_auto'] == original_cfg['camera']['settleplate']['crop_auto']
			assert after_save['camera']['plate']['led_top'] == original_cfg['camera']['plate']['led_top']
			assert after_save['db'] == original_cfg['db']

			print('6. End-to-end Flask wizard routes PASSED')
		finally:
			if prev_filepath:
				settings.set_path(prev_filepath)
				settings.load()


if __name__ == '__main__':
	try:
		# Verify draw_circle non-square fix too
		canvas = np.zeros((300, 400, 3), dtype=np.uint8)
		draw_circle(canvas, 0.5, 0.5, 0.25, color=(0, 255, 0))
		draw_rectangle(canvas, 0.2, 0.2, 0.3, 0.4, angle=15.0, color=(255, 0, 0), thickness=3)

		step1_res = test_step1_crop_from_ring()
		diffuser_cr = test_step2_diffuser(step1_res['cam_crop'])
		test_step3_settleplate(diffuser_cr)
		test_step4_white_paper(step1_res['crop_mask_cr'])
		test_settings_save_and_backup()
		test_flask_wizard_routes()
		print('\nALL CALIBRATION SUITE TESTS PASSED!')
	finally:
		settings._observer.stop()
		settings._observer.join()
