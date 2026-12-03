let savedGeneral = Object.assign({}, typeof INITIAL_GENERAL !== 'undefined' ? INITIAL_GENERAL : {});

function collectGeneralFromUI() {
	const result = {};
	$('.general-input').each(function () {
		const el = $(this);
		const key = el.data('key');
		const type = el.data('type');
		if (type === 'bool') {
			result[key] = el.is(':checked');
		} else if (type === 'int') {
			const raw = el.val().trim();
			result[key] = raw === '' ? '' : Number(raw);
		} else {
			result[key] = el.val();
		}
	});
	return result;
}

function applyGeneralToUI(config) {
	$('.general-input').each(function () {
		const el = $(this);
		const key = el.data('key');
		const type = el.data('type');
		const val = config[key];
		if (type === 'bool') {
			el.prop('checked', Boolean(val));
		} else {
			el.val(val !== undefined && val !== null ? val : '');
		}
	});
	updateDirtyIndicator();
}

function isDirty() {
	const current = collectGeneralFromUI();
	const keys = Object.keys(savedGeneral);
	for (let i = 0; i < keys.length; i++) {
		const key = keys[i];
		if (current[key] !== savedGeneral[key]) {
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
	$('.general-input').removeClass('is-invalid');
	$('.field-error-text').text('').hide();
}

function applyFieldErrors(fieldErrors) {
	if (!fieldErrors || typeof fieldErrors !== 'object') {
		return;
	}
	Object.keys(fieldErrors).forEach(function (key) {
		const input = $(`#general-${key}`);
		const errEl = $(`#error-${key}`);
		input.addClass('is-invalid');
		errEl.text(fieldErrors[key]).css('display', 'block');
	});
}

function saveGeneral() {
	hideSaveAlerts();
	clearFieldErrors();

	const btn = $('#btn-save');
	btn.prop('disabled', true);

	$.ajax({
		type: 'POST',
		contentType: 'application/json; charset=utf-8',
		url: '/admin/settings/save',
		dataType: 'json',
		data: JSON.stringify({
			general: collectGeneralFromUI(),
		}),
		success: function (data) {
			savedGeneral = Object.assign({}, data.general);
			applyGeneralToUI(savedGeneral);

			const msg = `Saved general settings to ${data.saved_file} (backup: ${data.backup_file}).`;
			$('#save-success-text').text(msg);
			$('#save-success').show();
		},
		error: function (xhr) {
			const resp = xhr.responseJSON || {};
			if (resp.field_errors) {
				applyFieldErrors(resp.field_errors);
			}
			$('#save-error').text(resp.error || 'Failed to save general settings.').show();
		},
		complete: function () {
			btn.prop('disabled', false);
		},
	});
}

function revertGeneral() {
	hideSaveAlerts();
	clearFieldErrors();
	applyGeneralToUI(savedGeneral);
}

$(document).ready(function () {
	$('#nav_settings').addClass('active');
	$('[data-toggle="tooltip"]').tooltip();

	applyGeneralToUI(savedGeneral);

	$('.general-input').on('input change', function () {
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

	$('#general-settings-form').on('submit', function (event) {
		event.preventDefault();
		saveGeneral();
	});

	$('#btn-save').on('click', saveGeneral);
	$('#btn-revert').on('click', revertGeneral);
});
