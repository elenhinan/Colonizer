let savedDb = Object.assign({}, typeof INITIAL_DB !== 'undefined' ? INITIAL_DB : {});

function collectDbFromUI() {
	const result = {};
	$('.db-input').each(function () {
		const el = $(this);
		const key = el.data('key');
		result[key] = el.val();
	});
	return result;
}

function applyDbToUI(config) {
	$('.db-input').each(function () {
		const el = $(this);
		const key = el.data('key');
		const val = config[key];
		el.val(val !== undefined && val !== null ? String(val) : '');
	});
	updateDirtyIndicator();
}

function isDirty() {
	const current = collectDbFromUI();
	const keys = Object.keys(savedDb);
	for (let i = 0; i < keys.length; i++) {
		const key = keys[i];
		const savedVal = savedDb[key] !== undefined && savedDb[key] !== null ? String(savedDb[key]) : '';
		const curVal = current[key] !== undefined && current[key] !== null ? String(current[key]) : '';
		if (curVal !== savedVal) {
			return true;
		}
	}
	return false;
}

function updateDirtyIndicator() {
	const dirty = isDirty();
	$('#unsaved-badge').toggle(dirty);
	$('#btn-revert').prop('disabled', !dirty);
}

function hideSaveAlerts() {
	$('#save-success').hide();
	$('#save-error').hide();
}

function clearFieldErrors() {
	$('.db-input').removeClass('is-invalid');
	$('.field-error-text').text('').hide();
}

function applyFieldErrors(fieldErrors) {
	if (!fieldErrors || typeof fieldErrors !== 'object') {
		return;
	}
	Object.keys(fieldErrors).forEach(function (key) {
		const input = $(`#db-${key}`);
		const errEl = $(`#error-${key}`);
		input.addClass('is-invalid');
		errEl.text(fieldErrors[key]).css('display', 'block');
	});
}

function resetTestPanel() {
	$('#db-test-summary').empty().append(
		$('<span>').addClass('badge badge-secondary').text('Not tested'),
		$('<span>').addClass('small text-muted ml-2').html('Click <strong>Test Connection</strong> to verify connectivity before saving.')
	);
	$('#db-test-details').hide().empty();
}

function renderTestResult(data) {
	const summary = $('#db-test-summary').empty();
	const details = $('#db-test-details').empty();

	if (data.ok) {
		summary.append(
			$('<span>').addClass('badge badge-success').text(`Connected (${data.latency_ms} ms)`)
		);
		if (data.table) {
			if (data.table_exists === true) {
				summary.append(
					$('<span>').addClass('badge badge-info ml-2').text(`Table "${data.table}" found`)
				);
			} else if (data.table_exists === false) {
				summary.append(
					$('<span>').addClass('badge badge-warning ml-2').text(`Table "${data.table}" not found`)
				);
			}
		}
		if (data.server_version) {
			details.append(
				$('<div>').addClass('text-muted').append(
					$('<strong>').text('Server: '),
					$('<span>').text(data.server_version)
				)
			).show();
		} else {
			details.hide();
		}
	} else {
		const latencyText = data.latency_ms !== undefined ? ` (${data.latency_ms} ms)` : '';
		summary.append(
			$('<span>').addClass('badge badge-danger').text(`Connection failed${latencyText}`)
		);
		if (data.error) {
			details.append(
				$('<div>').addClass('alert alert-danger py-1 px-2 mb-0 text-monospace').text(data.error)
			).show();
		} else {
			details.hide();
		}
	}
}

function testDbConnection() {
	hideSaveAlerts();
	clearFieldErrors();

	const btn = $('#btn-test-db');
	btn.prop('disabled', true);

	$('#db-test-summary').empty().append(
		$('<span>').addClass('badge badge-info').text('Testing...'),
		$('<span>').addClass('small text-muted ml-2').text('Connecting to SQL server (5s timeout)...')
	);
	$('#db-test-details').hide().empty();

	$.ajax({
		type: 'POST',
		contentType: 'application/json; charset=utf-8',
		url: '/admin/database/test',
		dataType: 'json',
		data: JSON.stringify({
			db: collectDbFromUI(),
		}),
		success: function (data) {
			renderTestResult(data);
		},
		error: function (xhr) {
			const resp = xhr.responseJSON || {};
			if (resp.field_errors) {
				applyFieldErrors(resp.field_errors);
			}
			renderTestResult({
				ok: false,
				error: resp.error || 'Failed to test database connection.',
			});
		},
		complete: function () {
			btn.prop('disabled', false);
		},
	});
}

function saveDb() {
	hideSaveAlerts();
	clearFieldErrors();

	const btn = $('#btn-save');
	btn.prop('disabled', true);

	$.ajax({
		type: 'POST',
		contentType: 'application/json; charset=utf-8',
		url: '/admin/database/save',
		dataType: 'json',
		data: JSON.stringify({
			db: collectDbFromUI(),
		}),
		success: function (data) {
			savedDb = Object.assign({}, data.db);
			applyDbToUI(savedDb);

			const msg = `Saved database settings to ${data.saved_file} (backup: ${data.backup_file}) and reconnected.`;
			$('#save-success-text').text(msg);
			$('#save-success').show();
		},
		error: function (xhr) {
			const resp = xhr.responseJSON || {};
			if (resp.field_errors) {
				applyFieldErrors(resp.field_errors);
			}
			$('#save-error').text(resp.error || 'Failed to save database settings.').show();
		},
		complete: function () {
			btn.prop('disabled', false);
		},
	});
}

function revertDb() {
	hideSaveAlerts();
	clearFieldErrors();
	applyDbToUI(savedDb);
	resetTestPanel();
}

$(document).ready(function () {
	$('#nav_settings').addClass('active');
	$('[data-toggle="tooltip"]').tooltip();

	applyDbToUI(savedDb);
	resetTestPanel();

	$('.db-input').on('input change', function () {
		const key = $(this).data('key');
		$(this).removeClass('is-invalid');
		$(`#error-${key}`).text('').hide();
		updateDirtyIndicator();
		hideSaveAlerts();
	});

	$('.btn-toggle-password').on('click', function () {
		const target = $($(this).data('target'));
		const icon = $(this).find('i');
		if (target.attr('type') === 'password') {
			target.attr('type', 'text');
			icon.removeClass('fa-eye').addClass('fa-eye-slash');
		} else {
			target.attr('type', 'password');
			icon.removeClass('fa-eye-slash').addClass('fa-eye');
		}
	});

	$('#database-settings-form').on('submit', function (event) {
		event.preventDefault();
		testDbConnection();
	});

	$('#btn-test-db').on('click', testDbConnection);
	$('#btn-save').on('click', saveDb);
	$('#btn-revert').on('click', revertDb);
});
