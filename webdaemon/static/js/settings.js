function initSettingsForm(options) {
	const cfg = Object.assign({
		initialConfig: {},
		inputSelector: '.settings-input',
		idPrefix: 'setting-',
		formSelector: '#settings-form',
		payloadKey: 'general',
		saveUrl: '',
		saveLabel: 'settings',
		saveSuccessSuffix: '',
		testUrl: null,
		testButtonSelector: '#btn-test-db',
	}, options || {});

	let savedConfig = Object.assign({}, cfg.initialConfig);

	function normalizeValue(type, val) {
		if (type === 'bool') {
			return Boolean(val);
		}
		if (type === 'int') {
			if (val === '' || val === null || val === undefined) {
				return '';
			}
			const num = Number(val);
			return Number.isNaN(num) ? String(val) : num;
		}
		return val !== undefined && val !== null ? String(val) : '';
	}

	function collectFromUI() {
		const result = {};
		$(cfg.inputSelector).each(function () {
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

	function applyToUI(config) {
		$(cfg.inputSelector).each(function () {
			const el = $(this);
			const key = el.data('key');
			const type = el.data('type');
			const val = config[key];
			if (type === 'bool') {
				el.prop('checked', Boolean(val));
			} else {
				el.val(val !== undefined && val !== null ? String(val) : '');
			}
		});
		updateDirtyIndicator();
	}

	function isDirty() {
		const current = collectFromUI();
		let dirty = false;
		$(cfg.inputSelector).each(function () {
			const el = $(this);
			const key = el.data('key');
			const type = el.data('type');
			if (normalizeValue(type, current[key]) !== normalizeValue(type, savedConfig[key])) {
				dirty = true;
				return false;
			}
		});
		return dirty;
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
		$(cfg.inputSelector).removeClass('is-invalid');
		$('.field-error-text').text('').hide();
	}

	function applyFieldErrors(fieldErrors) {
		if (!fieldErrors || typeof fieldErrors !== 'object') {
			return;
		}
		Object.keys(fieldErrors).forEach(function (key) {
			const input = $(`#${cfg.idPrefix}${key}`);
			const errEl = $(`#error-${key}`);
			input.addClass('is-invalid');
			errEl.text(fieldErrors[key]).css('display', 'block');
		});
	}

	function resetTestPanel() {
		if (!cfg.testUrl) {
			return;
		}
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
			if (data.server_time_utc !== undefined) {
				summary.append(
					$('<span>').addClass('badge badge-success').text(`Reachable (${data.latency_ms} ms)`),
					$('<span>').addClass('badge badge-info ml-2').text(`Offset: ${data.offset_ms} ms`),
					$('<span>').addClass('badge badge-secondary ml-2').text(`Stratum ${data.stratum}`)
				);
				details.append(
					$('<div>').addClass('text-muted').append(
						$('<strong>').text('NTP Server Time: '),
						$('<span>').addClass('text-monospace').text(data.server_time_utc)
					)
				).show();
				return;
			}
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

	function runConnectionTest() {
		if (!cfg.testUrl) {
			return;
		}
		hideSaveAlerts();
		clearFieldErrors();

		const btn = $(cfg.testButtonSelector);
		btn.prop('disabled', true);

		$('#db-test-summary').empty().append(
			$('<span>').addClass('badge badge-info').text('Testing...'),
			$('<span>').addClass('small text-muted ml-2').text(cfg.testingMessage || 'Connecting to server...')
		);
		$('#db-test-details').hide().empty();

		const body = {};
		body[cfg.payloadKey] = collectFromUI();

		$.ajax({
			type: 'POST',
			contentType: 'application/json; charset=utf-8',
			url: cfg.testUrl,
			dataType: 'json',
			data: JSON.stringify(body),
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

	function saveSettings() {
		hideSaveAlerts();
		clearFieldErrors();

		const btn = $('#btn-save');
		btn.prop('disabled', true);

		const body = {};
		body[cfg.payloadKey] = collectFromUI();

		$.ajax({
			type: 'POST',
			contentType: 'application/json; charset=utf-8',
			url: cfg.saveUrl,
			dataType: 'json',
			data: JSON.stringify(body),
			success: function (data) {
				savedConfig = Object.assign({}, data[cfg.payloadKey]);
				applyToUI(savedConfig);

				let msg = `Saved ${cfg.saveLabel} to ${data.saved_file} (backup: ${data.backup_file})${cfg.saveSuccessSuffix}.`;
				if (data.host_apply && data.host_apply.message) {
					msg += ` ${data.host_apply.message}`;
				}
				$('#save-success-text').text(msg);
				$('#save-success').show();
			},
			error: function (xhr) {
				const resp = xhr.responseJSON || {};
				if (resp.field_errors) {
					applyFieldErrors(resp.field_errors);
				}
				$('#save-error').text(resp.error || `Failed to save ${cfg.saveLabel}.`).show();
			},
			complete: function () {
				btn.prop('disabled', false);
			},
		});
	}

	function revertSettings() {
		hideSaveAlerts();
		clearFieldErrors();
		applyToUI(savedConfig);
		resetTestPanel();
	}

	$('#nav_settings').addClass('active');
	$('[data-toggle="tooltip"]').tooltip();

	applyToUI(savedConfig);
	resetTestPanel();

	$(cfg.inputSelector).on('input change', function () {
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

	$(cfg.formSelector).on('submit', function (event) {
		event.preventDefault();
		if (cfg.testUrl) {
			runConnectionTest();
		} else {
			saveSettings();
		}
	});

	if (cfg.testUrl) {
		$(cfg.testButtonSelector).on('click', runConnectionTest);
	}
	$('#btn-save').on('click', saveSettings);
	$('#btn-revert').on('click', revertSettings);
}

$(document).ready(function () {
	if (typeof SETTINGS_PAGE_CONFIG !== 'undefined') {
		initSettingsForm(SETTINGS_PAGE_CONFIG);
	}
});
