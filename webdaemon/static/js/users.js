let usersList = Array.isArray(typeof INITIAL_USERS !== 'undefined' ? INITIAL_USERS : null)
	? INITIAL_USERS.slice()
	: [];

function showSuccess(msg) {
	$('#user-error').hide();
	$('#user-success').text(msg).show();
}

function showError(msg) {
	$('#user-success').hide();
	$('#user-error').text(msg).show();
}

function hideAlerts() {
	$('#user-success').hide();
	$('#user-error').hide();
}

function updateUserCount() {
	const count = usersList.length;
	$('#user-count-badge').text(`${count} user${count === 1 ? '' : 's'}`);
}

function renderStatusBadges(u) {
	const wrap = $('<div>');
	if (!u.enabled) {
		wrap.append($('<span>').addClass('badge badge-secondary mr-1').text('Disabled'));
	} else if (u.locked) {
		wrap.append($('<span>').addClass('badge badge-danger mr-1').text('Locked'));
	} else {
		wrap.append($('<span>').addClass('badge badge-success mr-1').text('Active'));
	}
	if (u.must_change_password) {
		wrap.append($('<span>').addClass('badge badge-warning mr-1').text('Must change pwd'));
	} else if (u.expired) {
		wrap.append($('<span>').addClass('badge badge-warning mr-1').text('Pwd expired'));
	}
	return wrap;
}

function renderUsersTable() {
	const tbody = $('#users-tbody').empty();
	updateUserCount();

	if (usersList.length === 0) {
		tbody.append(
			$('<tr>').append(
				$('<td>').attr('colspan', 6).addClass('text-center text-muted py-3').text('No database users created yet.')
			)
		);
		return;
	}

	usersList.sort((a, b) => a.username.localeCompare(b.username));

	usersList.forEach(function (u) {
		const tr = $('<tr>').attr('data-user-id', u.id);
		if (!u.enabled) {
			tr.addClass('text-muted');
		}

		// Username
		const tdUser = $('<td>').addClass('text-monospace font-weight-bold align-middle').text(u.username);
		if (u.is_self) {
			tdUser.append($('<span>').addClass('badge badge-info ml-1').text('you'));
		}

		// Role dropdown
		const roleSelect = $('<select>')
			.addClass('form-control form-control-sm user-role-select')
			.prop('disabled', u.is_self);
		USER_ROLES.forEach(function (r) {
			roleSelect.append(
				$('<option>').val(r).text(r.charAt(0).toUpperCase() + r.slice(1)).prop('selected', u.role === r)
			);
		});
		const tdRole = $('<td>').addClass('align-middle').append(roleSelect);

		// Enabled switch
		const switchId = `user-enabled-${u.id}`;
		const switchInput = $('<input>')
			.attr({ type: 'checkbox', id: switchId })
			.addClass('custom-control-input user-enabled-toggle')
			.prop('checked', u.enabled)
			.prop('disabled', u.is_self);
		const switchWrap = $('<div>').addClass('custom-control custom-switch')
			.append(switchInput, $('<label>').addClass('custom-control-label').attr('for', switchId).text(u.enabled ? 'Yes' : 'No'));
		const tdEnabled = $('<td>').addClass('align-middle').append(switchWrap);

		// Last password change
		const tdPwdDate = $('<td>').addClass('text-monospace text-nowrap align-middle').text(u.password_changed_at || '-');

		// Status
		const tdStatus = $('<td>').addClass('align-middle').append(renderStatusBadges(u));

		// Actions
		const tdActions = $('<td>').addClass('text-nowrap align-middle');
		const btnReset = $('<button>')
			.attr({ type: 'button', title: 'Reset password' })
			.addClass('btn btn-outline-warning btn-sm mr-1 btn-open-reset')
			.append($('<i>').addClass('fa fa-key mr-1'), 'Reset Password');
		tdActions.append(btnReset);

		if (u.locked || u.failed_attempts > 0) {
			const btnUnlock = $('<button>')
				.attr({ type: 'button', title: 'Clear lockout and failed attempts' })
				.addClass('btn btn-outline-info btn-sm btn-unlock-user')
				.append($('<i>').addClass('fa fa-unlock mr-1'), 'Unlock');
			tdActions.append(btnUnlock);
		}

		tr.append(tdUser, tdRole, tdEnabled, tdPwdDate, tdStatus, tdActions);
		tbody.append(tr);
	});
}

function upsertUser(updatedUser) {
	const idx = usersList.findIndex(u => u.id === updatedUser.id);
	if (idx === -1) {
		usersList.push(updatedUser);
	} else {
		usersList[idx] = updatedUser;
	}
	renderUsersTable();
}

function clearCreateErrors() {
	$('#new-username, #new-role, #new-password').removeClass('is-invalid');
	$('#err-new-username, #err-new-role, #err-new-password').text('');
}

function createUser() {
	hideAlerts();
	clearCreateErrors();

	const btn = $('#btn-create-user');
	btn.prop('disabled', true);

	$.ajax({
		type: 'POST',
		contentType: 'application/json; charset=utf-8',
		url: '/admin/users/create',
		dataType: 'json',
		data: JSON.stringify({
			username: $('#new-username').val(),
			role: $('#new-role').val(),
			password: $('#new-password').val(),
			enabled: $('#new-enabled').is(':checked'),
			must_change_password: $('#new-must-change').is(':checked'),
		}),
		success: function (data) {
			upsertUser(data.user);
			$('#new-username').val('');
			$('#new-password').val('');
			$('#new-role').val('operator');
			$('#new-enabled').prop('checked', true);
			$('#new-must-change').prop('checked', true);
			showSuccess(`Created user '${data.user.username}' (${data.user.role}).`);
		},
		error: function (xhr) {
			const resp = xhr.responseJSON || {};
			if (resp.field_errors) {
				Object.keys(resp.field_errors).forEach(function (k) {
					$(`#new-${k}`).addClass('is-invalid');
					$(`#err-new-${k}`).text(resp.field_errors[k]);
				});
			}
			showError(resp.error || 'Failed to create user.');
		},
		complete: function () {
			btn.prop('disabled', false);
		},
	});
}

function updateUserRow(tr) {
	hideAlerts();
	const userId = tr.data('user-id');
	const role = tr.find('.user-role-select').val();
	const enabled = tr.find('.user-enabled-toggle').is(':checked');

	$.ajax({
		type: 'POST',
		contentType: 'application/json; charset=utf-8',
		url: `/admin/users/${userId}/update`,
		dataType: 'json',
		data: JSON.stringify({ role: role, enabled: enabled }),
		success: function (data) {
			upsertUser(data.user);
			showSuccess(`Updated user '${data.user.username}' (${data.user.role}, ${data.user.enabled ? 'enabled' : 'disabled'}).`);
		},
		error: function (xhr) {
			const resp = xhr.responseJSON || {};
			showError(resp.error || 'Failed to update user.');
			renderUsersTable();
		},
	});
}

$(document).ready(function () {
	$('#nav_settings').addClass('active');
	$('[data-toggle="tooltip"]').tooltip();

	renderUsersTable();

	$('#create-user-form').on('submit', function (event) {
		event.preventDefault();
		createUser();
	});

	$('#users-tbody').on('change', '.user-role-select, .user-enabled-toggle', function () {
		updateUserRow($(this).closest('tr'));
	});

	$('#users-tbody').on('click', '.btn-open-reset', function () {
		const userId = $(this).closest('tr').data('user-id');
		const u = usersList.find(item => item.id === userId);
		if (!u) return;
		$('#reset-modal-userid').val(u.id);
		$('#reset-modal-username').text(u.username);
		$('#reset-modal-password').val('').attr('type', 'password');
		$('#reset-modal-must-change').prop('checked', true);
		$('#reset-modal-error').hide().text('');
		$('#resetPasswordModal').modal('show');
	});

	$('#btn-confirm-reset').on('click', function () {
		const userId = $('#reset-modal-userid').val();
		const password = $('#reset-modal-password').val();
		const mustChange = $('#reset-modal-must-change').is(':checked');
		const btn = $(this).prop('disabled', true);
		$('#reset-modal-error').hide().text('');

		$.ajax({
			type: 'POST',
			contentType: 'application/json; charset=utf-8',
			url: `/admin/users/${userId}/reset-password`,
			dataType: 'json',
			data: JSON.stringify({ password: password, must_change_password: mustChange }),
			success: function (data) {
				upsertUser(data.user);
				$('#resetPasswordModal').modal('hide');
				showSuccess(`Password reset for '${data.user.username}'.`);
			},
			error: function (xhr) {
				const resp = xhr.responseJSON || {};
				$('#reset-modal-error').text(resp.error || 'Failed to reset password.').show();
			},
			complete: function () {
				btn.prop('disabled', false);
			},
		});
	});

	$('#users-tbody').on('click', '.btn-unlock-user', function () {
		hideAlerts();
		const userId = $(this).closest('tr').data('user-id');
		$.ajax({
			type: 'POST',
			contentType: 'application/json; charset=utf-8',
			url: `/admin/users/${userId}/unlock`,
			dataType: 'json',
			data: JSON.stringify({}),
			success: function (data) {
				upsertUser(data.user);
				showSuccess(`Unlocked account '${data.user.username}'.`);
			},
			error: function (xhr) {
				const resp = xhr.responseJSON || {};
				showError(resp.error || 'Failed to unlock user.');
			},
		});
	});

	$(document).on('click', '.btn-toggle-password', function () {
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
});
