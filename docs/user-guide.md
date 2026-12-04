# Colonizer User Guide

This guide describes normal day-to-day use of Colonizer as well as administrator configuration and GxP audit features.

---

## 1. Logging In, Roles & Navigation

### User Roles
Colonizer supports three database-backed user roles (managed under **Settings → Users**), plus a break-glass `admin` account:

| Role | Capabilities |
| :--- | :--- |
| **Operator** | Register plates, scan/count plates, capture camera images, view/edit own recent plates (within configured grace period), change own password. |
| **Observer** | Read-only access to **List** and **Settleplate** details (including Audit History). Cannot register, scan, edit, or invalidate records. |
| **Admin** | Full access to all operator features plus bulk invalidation, viewing invalidated records, **HiScore**, and all **Settings** pages including **Audit Trail**. |

### Password Policy & Lockout
- Passwords follow the policy configured in **Settings → General** (minimum length, complexity, expiry, minimum password age, and failed-login lockout).
- Users with a newly created or reset password are automatically redirected to **Password** (`/change-password`) on first login.
- Sessions automatically expire after the configured inactivity timeout.

### Navigation Bar & Status Indicators
The top-right corner of the navigation bar displays four live system health indicators (green = online/ready):
1. **Camera** — Connection to `hwlayer` and Pi HQ Camera readiness.
2. **SQL** — Connectivity to the configured MSSQL or PostgreSQL database.
3. **Filesystem** — Whether the configured SMB/storage mountpoint (`/mnt/data`) is mounted.
4. **NTP Time Sync** — Whether the host clock is synchronized via NTP.

<!-- Screenshot placeholder: docs/images/01-login.png -->
<!-- Screenshot placeholder: docs/images/02-navbar-status.png -->

---

## 2. Normal Workflow

### Step 1: Registering Settleplates (**Register**)
Before incubating settleplates, register them so each plate's barcode is linked to its batch, location, lot number, and expiry date. Barcodes are scanned using a **2D DataMatrix barcode scanner** connected as a USB keyboard wedge to the client computer.

1. Open **Register** (`/settleplate/register`).
2. Scan the **Batch** 2D DataMatrix barcode (or enter it manually). Existing plates already registered for that batch appear in the table.
3. Scan the **Location** barcode.
4. Scan each settleplate's **Serial / Barcode** label. Colonizer parses the serial, lot number, and expiry date using the configured barcode patterns and stores a registration record (`Counts = -1`).

<!-- Screenshot placeholder: docs/images/03-register.png -->

### Positive Control / Growth Promotion Test (New Plate Lot)
When a new batch/lot of settleplates is received, verify that the agar supports microbial growth before releasing the lot for lab use:
1. Perform a growth promotion test on a sample plate from the new lot (e.g., press a finger onto the agar) and incubate it.
2. Register and scan the plate using the configured positive control location (default: `PositiveTest`, set under **Settings → General**).
3. When **Positive Control Required** is enabled, Colonizer checks that a positive growth test has been recorded for the lot.

### Step 2: Scanning & Counting Plates (**Scan**)
After incubation (incubation schedule is defined by the user/SOP — typically **3 days** and **7 days**), image and count each plate:

1. Open **Scan** (`/settleplate/scan`).
2. Place the settleplate inside the Colonizer light box and scan its 2D DataMatrix barcode with the scanner.
   - Colonizer looks up the plate's registration record and displays previous readout timepoints (`dT` in hours since registration).
3. Capture the plate image.
   - If **Auto-count Colonies** is enabled, Colonizer automatically runs ONNX/YOLO colony detection and draws bounding boxes over detected CFUs.
   - You can also trigger AI detection manually with the **AI count** (magic wand) button.
4. **Review & manually adjust CFU markers:**
   - **Green-yellow box (100% opacity):** Counted CFU — either above the high-confidence threshold (`confidence_threshold_high`, default `50%`) or manually accepted/drawn by the operator.
   - **Red box (25% opacity):** Low-confidence candidate (between `confidence_threshold_low`, default `20%`, and `confidence_threshold_high`) or an AI detection manually rejected by the operator. **Not counted** unless clicked.
   - **Hover over any box:** Highlights the border and displays the AI confidence score (`%`) inside the box.
   - **Left-click any box:** Toggles it between **counted** (green-yellow) and **not counted** (red), updating the `Counts` field immediately.
   - **Add a missed colony manually:** Hold **`Ctrl`** (the cursor switches to a crosshair) and **left-click + drag** an orange preview rectangle around the colony. When you release the mouse button, Colonizer automatically refines the box tightly around the colony and adds it as a counted (green-yellow) CFU.
5. Verify the final colony count and submit/save the scan. Colonizer stores the count, colony coordinates, JPEG image, and SHA-256 `ImageHash` in the database.

<!-- Screenshot placeholder: docs/images/04-scan-cfu.png -->

### Step 3: Reviewing Plates (**List** & **Settleplate Detail**)
1. Open **List** (`/settleplate/list`).
2. Filter records by **From / To** date range (defaults to the last 7 days) and optional **Batch** substring.
3. Click any row to open the **Settleplate Detail** view (`/settleplate/<id>`):
   - Displays the plate metadata, captured image with CFU overlay, and SHA-256 **Image Hash**.
   - **Editing:** Operators (within the configured `grace_period` and `sameuser` rules) and Admins can edit counts/markers or metadata. Every edit requires a **Reason for change**, which is recorded in the immutable **Audit Trail**.
   - **Audit History:** Expand the collapsible **Audit History** card at the bottom of the page to inspect every recorded change (timestamp in UTC, user, action, field, old/new values with hover tooltips, and reason).
4. **Invalidating Records (Admin only):**
   - Admins can invalidate single records from the Settleplate view or multiple records from **List**.
   - An **Invalidation Reason** is mandatory. Invalidated records are moved to `SETTLEPLATE_DELETED` (never hard-deleted) and logged in `AUDIT_LOG`.
   - Admins can check **Show invalidated** in **List** to inspect archived/invalidated records.

<!-- Screenshot placeholder: docs/images/05-list.png -->
<!-- Screenshot placeholder: docs/images/06-settleplate-detail.png -->
<!-- Screenshot placeholder: docs/images/07-settleplate-audit-history.png -->

### Step 4: Ad-hoc Camera Capture (**Camera**)
- **Camera** (`/images/capture`) allows operators and admins to take standalone photographs of plates and save them to the configured `Image Save Path` (optionally audited when `audit_log_image_capture` is enabled).

<!-- Screenshot placeholder: docs/images/08-camera-capture.png -->

### HiScore (Admin)
- **HiScore** (`/hiscore/...`) summarizes colony count trends across time windows (All time, Last year, Last month) globally or for a specific location.

### LabLogic PETRA LIMS Integration
Colonizer writes settleplate registrations and scan results directly to the configured SQL database (`SETTLEPLATE` table). When integrated with **LabLogic PETRA LIMS**, PETRA reads the SQL database directly and uses the `SETTLEPLATE.Exported` flag to track which records have been imported.

---

## 3. Administrator Settings

All pages under **Settings** are restricted to `admin` users. Every configuration change creates a timestamped backup of the config file and writes field-level diffs to `AUDIT_LOG` (with passwords automatically redacted as `***`).

- **Settings → General (`/admin/settings`):** Break-glass admin password, username rules, session timeout, edit grace period, password & lockout policy, image save path, auto-count, same-user edit rule, positive control settings, and optional audit toggles (`audit_log_creation`, `audit_log_image_capture`).
- **Settings → Database (`/admin/database`):** Configure MSSQL or PostgreSQL connection parameters (supports `${DB_*}` environment variable placeholders) and run a live **Test Connection** before saving.
- **Settings → SMB Mount (`/admin/smb`):** Configure a Windows/SMB share (`//server/share` or `\\server\share`), mountpoint (`/mnt/data`), credentials, domain, and SMB version (`3.0`, `3.1.1`, `2.1`, `auto`). Includes **Test Connection**, **Mount Now**, **Unmount**, and automatic startup/periodic remounting.
- **Settings → Time / NTP (`/admin/ntp`):** Inspect host clock synchronization status (`chrony`, `systemd-timedated`, or Linux kernel `adjtimex`), query an NTP server directly to check reachability and clock offset, and save NTP settings.
- **Settings → Users (`/admin/users`):** Create, edit, disable, unlock, and reset passwords for `operator`, `observer`, and `admin` accounts.
- **Settings → Camera (`/calibrate`):** Interactive camera calibration wizard for exposure, white balance, crop, and illumination settings.
  - **When to calibrate:** On initial installation, **yearly**, or whenever image quality degrades.
  - **Reference target:** Place a **~5 × 5 cm piece of white copy paper** in the light box as the calibration reference when prompted by the wizard.
- **Settings → Barcodes (`/admin/barcodes`):** Manage and live-test regex patterns for `user`, `batch`, `location`, and `settleplate` barcodes before saving.
- **Settings → Audit Trail (`/admin/audit`):** Filterable QA viewer for `AUDIT_LOG` (by date, user, action, entity type, or search text) with one-click **CSV Export**.

<!-- Screenshot placeholders: docs/images/09-settings-general.png through 16-audit-trail.png -->
