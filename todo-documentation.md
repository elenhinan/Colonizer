# Documentation Screenshot Checklist

Save captured screenshots to `docs/images/` using the filenames below, then replace the HTML comment placeholders in `docs/user-guide.md` (and optionally `docs/installation-rpi-docker.md`) with Markdown image links (e.g. `![Login](images/01-login.png)`).

> **Tip:** Use a test/debug instance (`docker compose --profile local-db up -d`) with non-sensitive sample data and no real passwords or production server hostnames visible.

## Core Operator Workflows (`docs/user-guide.md`)

- [ ] `docs/images/01-login.png` — `/login`: Login screen showing username/password fields.
- [ ] `docs/images/02-navbar-status.png` — Cropped top navigation bar showing logged-in user/role and all 4 green status indicators (Camera, SQL, Filesystem, NTP).
- [ ] `docs/images/03-register.png` — `/settleplate/register`: Batch, location, and serial fields populated with recent registered plates listed below.
- [ ] `docs/images/04-scan-cfu.png` — `/settleplate/scan`: Captured settleplate image with AI-detected CFU bounding boxes, manual override/drawn box example, count readout, and plate info/timepoints.
- [ ] `docs/images/05-list.png` — `/settleplate/list`: Filtered list of plates (date range + batch filter), showing both registrations and scanned counts (and optionally the Admin **Show invalidated** checkbox & bulk invalidation bar).
- [ ] `docs/images/06-settleplate-detail.png` — `/settleplate/<id>`: Settleplate detail view showing metadata, captured plate image with CFU overlay, SHA-256 Image Hash, and Save/Invalidate buttons.
- [ ] `docs/images/07-settleplate-audit-history.png` — `/settleplate/<id>`: Expanded **Audit History** card at the bottom showing an edit record with old/new values and reason.
- [ ] `docs/images/08-camera-capture.png` — `/images/capture`: Standalone camera capture screen with a sample plate image.

## Administrator Settings (`docs/user-guide.md` & `docs/installation-rpi-docker.md`)

- [ ] `docs/images/09-settings-general.png` — `/admin/settings`: General settings page showing Authentication/Password Policy, Storage, and Workflow sections.
- [ ] `docs/images/10-settings-database.png` — `/admin/database`: Database settings page with a successful green **Test Connection** result.
- [ ] `docs/images/11-settings-smb.png` — `/admin/smb`: SMB Mount page showing **Mounted** status, writable badge, and a successful **Test Connection** result (with password field blank/masked).
- [ ] `docs/images/12-settings-ntp.png` — `/admin/ntp`: Time / NTP page showing **Synchronized** Host Clock Status (`kernel-adjtimex` or `chrony`) and a green **NTP Server Test** result.
- [ ] `docs/images/13-settings-users.png` — `/admin/users`: Users management table showing sample `admin`, `operator`, and `observer` accounts and action buttons.
- [ ] `docs/images/14-calibrate.png` — `/calibrate`: Camera calibration wizard showing live preview and calibration steps.
- [ ] `docs/images/15-settings-barcodes.png` — `/admin/barcodes`: Barcode regex editor with a live test match highlighted.
- [ ] `docs/images/16-audit-trail.png` — `/admin/audit`: QA Audit Trail viewer showing filtered `AUDIT_LOG` entries (including redacted `***` password entry) and the **Export CSV** button.

## Optional Hardware / Setup Photos (`docs/installation-rpi-docker.md`)

- [ ] `docs/images/17-hardware-lightbox.jpg` — Photo of the physical Colonizer light box / Raspberry Pi HQ Camera setup showing how a settleplate is positioned for scanning.
