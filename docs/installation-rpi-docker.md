# Raspberry Pi Installation (Native `hwlayer` + Docker Compose)

This guide covers installing Colonizer on a **Raspberry Pi (64-bit / `arm64`)** where:
- **`hwlayer`** runs natively on the Raspberry Pi host (direct access to `libcamera`/`picamera2` and SPI NeoPixel LEDs), exposing a token-authenticated ZeroMQ TCP endpoint.
- **`webdaemon`**, **`nginx`**, **`redis`** (and optionally **`postgres`**) run as Docker containers via Docker Compose.

> **Note:** Because `hwlayer` communicates over ZeroMQ TCP, `webdaemon` can also run on a separate x86-64 server by setting `HWLAYER_HOST` to the Raspberry Pi's IP address.

---

## 1. Raspberry Pi Host Prerequisites

1. **OS:** Raspberry Pi OS 64-bit (Bookworm or newer, `aarch64`/`arm64`).
2. **Enable SPI (for NeoPixel illumination):**
   ```bash
   sudo raspi-config nonint do_spi 0
   ```
3. **Install Docker & Docker Compose v2:**
   ```bash
   curl -fsSL https://get.docker.com | sudo sh
   sudo usermod -aG docker "$USER"
   ```
   Log out and back in so group membership takes effect.
4. **Host NTP time synchronization (recommended for EU GMP Annex 11 audit timestamps):**
   ```bash
   sudo apt update && sudo apt install -y chrony
   sudo systemctl enable --now chrony
   ```
   Configure `/etc/chrony/chrony.conf` (or `/etc/chrony/conf.d/`) to point to your lab/hospital NTP server. Docker containers share the host kernel clock, and Colonizer verifies host sync status automatically via `adjtimex`.
5. **(Optional) Silence Redis overcommit warning on host:**
   ```bash
   echo 'vm.overcommit_memory = 1' | sudo tee /etc/sysctl.d/99-redis.conf
   sudo sysctl -p /etc/sysctl.d/99-redis.conf
   ```

---

## 2. Install `hwlayer` on the Raspberry Pi Host

1. Install system camera libraries and clone the repository:
   ```bash
   sudo apt update
   sudo apt install -y --no-install-recommends \
     git python3-venv python3-libcamera python3-kms++ libcamera-dev libcap-dev

   sudo mkdir -p /app
   sudo chown "$USER":"$USER" /app
   git clone https://github.com/elenhinan/Colonizer.git /app/Colonizer
   cd /app/Colonizer
   ```
2. Create a virtualenv with `--system-site-packages` (required for `python3-libcamera` / `python3-kms++`) and install `hwlayer` dependencies:
   ```bash
   python3 -m venv --system-site-packages /app/Colonizer/venv
   /app/Colonizer/venv/bin/pip install --upgrade pip
   /app/Colonizer/venv/bin/pip install -r /app/Colonizer/hwlayer/requirements.txt
   ```
3. Generate a shared secret token for ZeroMQ authentication between `webdaemon` and `hwlayer`:
   ```bash
   openssl rand -hex 32
   ```
   Save this value — you will use it as `HWLAYER_TOKEN` for both `hwlayer` and Docker Compose.
4. Create a systemd service `/etc/systemd/system/colonizer-hw.service`:
   ```ini
   [Unit]
   Description=Colonizer Hardware Layer (Camera & Illumination)
   After=network-online.target
   Wants=network-online.target

   [Service]
   Type=simple
   User=pi
   SupplementaryGroups=video gpio spi
   WorkingDirectory=/app/Colonizer
   Environment=HWLAYER_BIND=0.0.0.0
   Environment=HWLAYER_PORT=3117
   Environment=HWLAYER_TOKEN=REPLACE_WITH_YOUR_GENERATED_TOKEN
   ExecStart=/app/Colonizer/venv/bin/python3 -m hwlayer.server
   Restart=always
   RestartSec=3

   [Install]
   WantedBy=multi-user.target
   ```
   *(Adjust `User=` to your Raspberry Pi service account, e.g. `colonizer` or `pi`.)*
5. Enable and start `hwlayer`:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now colonizer-hw
   sudo systemctl status colonizer-hw
   ```

---

## 3. Configure Environment Variables & Start Docker Compose

`docker-compose.yml` reads configuration from environment variables (or a `.env` file in `/app/Colonizer`).

### Option A: Using a `.env` file (Recommended for production)

Copy `.env.example` to `.env` and edit it:
```bash
cd /app/Colonizer
cp .env.example .env
chmod 600 .env
```

Example `.env` for **external Microsoft SQL Server**:
```dotenv
# Pin to a validated release tag for GAMP5 deployments
COLONIZER_IMAGE=ghcr.io/elenhinan/colonizer-web:v2.3.0
HTTP_PORT=80
SETTLEPLATE_CONFIG=production

# External MSSQL database
DB_TYPE=mssql
DB_DRIVER=ODBC Driver 18 for SQL Server
DB_HOST=sql.lab.local
DB_PORT=1433
DB_NAME=Colonizer
DB_USER=colonizer
DB_PASSWORD=your-sql-password

# Native hwlayer on the same Raspberry Pi host
HWLAYER_HOST=host.docker.internal
HWLAYER_PORT=3117
HWLAYER_TOKEN=REPLACE_WITH_YOUR_GENERATED_TOKEN
```

Example `.env` for **bundled PostgreSQL container (`local-db` profile)**:
```dotenv
COMPOSE_PROFILES=local-db
COLONIZER_IMAGE=ghcr.io/elenhinan/colonizer-web:v2.3.0
HTTP_PORT=80
SETTLEPLATE_CONFIG=production

DB_TYPE=postgresql
DB_DRIVER=psycopg2
DB_HOST=postgres
DB_PORT=5432
DB_NAME=colonizer
DB_USER=colonizer
DB_PASSWORD=strong-local-pg-password

HWLAYER_HOST=host.docker.internal
HWLAYER_PORT=3117
HWLAYER_TOKEN=REPLACE_WITH_YOUR_GENERATED_TOKEN
```

Then start the stack:
```bash
docker compose pull
docker compose up -d
```

### Option B: Exporting environment variables inline before `docker compose up`

If you prefer not to store secrets in `.env`, export the variables in your shell right before starting Compose:
```bash
cd /app/Colonizer

export COLONIZER_IMAGE="ghcr.io/elenhinan/colonizer-web:v2.3.0"
export HTTP_PORT=80
export SETTLEPLATE_CONFIG="production"
export DB_TYPE="mssql"
export DB_DRIVER="ODBC Driver 18 for SQL Server"
export DB_HOST="sql.lab.local"
export DB_PORT=1433
export DB_NAME="Colonizer"
export DB_USER="colonizer"
export DB_PASSWORD="your-sql-password"
export HWLAYER_HOST="host.docker.internal"
export HWLAYER_PORT=3117
export HWLAYER_TOKEN="REPLACE_WITH_YOUR_GENERATED_TOKEN"

docker compose up -d
```
*(If using the bundled PostgreSQL container, also export `COMPOSE_PROFILES=local-db` or pass `--profile local-db` to `docker compose`.)*

---

## 4. Verify Containers & First-Boot Setup

1. Check container status:
   ```bash
   docker compose ps
   ```
   Expected running containers:
   - `colonizer-nginx`
   - `colonizer-webdaemon`
   - `colonizer-redis`
   - `colonizer-postgres` *(only when `local-db` profile is enabled)*
2. Open `http://<raspberry-pi-ip>/` in a browser and log in with the break-glass `admin` account (default password `admin` from `config/default.json`).
3. Immediately complete initial setup in **Settings**:
   - **Settings → General:** Change the break-glass `admin` password (`adminpwd`) and verify `Image Save Path` and workflow options.
   - **Settings → Users:** Create named `admin`, `operator`, and `observer` accounts (do not share the break-glass `admin` account for daily use).
   - **Settings → Database:** Click **Test Connection** to confirm database connectivity.
   - **Settings → SMB Mount:** Enter the Windows share path (`//server/share`), username, password, and domain (if applicable), click **Test Connection**, enable auto-mount, and click **Save & Apply**.
   - **Settings → Time / NTP:** Confirm **Host Clock Status** shows **Synchronized** and test your lab NTP server.
   - **Settings → Camera:** Run the camera calibration wizard (using a ~5 × 5 cm piece of white copy paper) if this is a new hardware unit.
   - **Settings → Barcodes:** Verify regex patterns match your plate/batch/location barcode formats.
4. Confirm all four navbar status icons (Camera, SQL, Filesystem, NTP) turn green.

---

## 5. Enabling HTTPS with a Signed Certificate (Nginx)

For GxP / production deployments, TLS should be terminated in `colonizer-nginx` using a certificate signed by your organization's CA:

1. Place the certificate chain and private key on the host (e.g. `/app/Colonizer/certs/fullchain.pem` and `/app/Colonizer/certs/privkey.pem`, with `chmod 600 privkey.pem`).
2. Expose port `443` and mount `./certs:/etc/nginx/certs:ro` on the `nginx` service in `docker-compose.yml`:
   ```yaml
   nginx:
     ports:
       - "${HTTP_PORT:-80}:80"
       - "${HTTPS_PORT:-443}:443"
     volumes:
       - ./docker/nginx.conf:/etc/nginx/conf.d/default.conf:ro
       - ./certs:/etc/nginx/certs:ro
       - static_files:/src/static:ro
   ```
3. Update `docker/nginx.conf` to redirect HTTP to HTTPS and serve TLS on port 443:
   ```nginx
   upstream colonizer_webdaemon {
       server webdaemon:8000 fail_timeout=0;
   }

   server {
       listen 80;
       server_name _;
       return 301 https://$host$request_uri;
   }

   server {
       listen 443 ssl;
       http2 on;
       server_name _;
       client_max_body_size 32M;

       ssl_certificate     /etc/nginx/certs/fullchain.pem;
       ssl_certificate_key /etc/nginx/certs/privkey.pem;
       ssl_protocols       TLSv1.2 TLSv1.3;

       location /static/ {
           alias /src/static/;
       }

       location ~* ^/(?:favicon|apple-touch-icon|android-chrome-|mstile-|safari-pinned-tab\.svg|browserconfig\.xml|manifest\.json) {
           root /src/static/favicon;
       }

       location / {
           proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
           proxy_set_header X-Forwarded-Proto $scheme;
           proxy_set_header Host $http_host;
           proxy_redirect off;
           proxy_pass http://colonizer_webdaemon;
       }
   }
   ```
4. Apply the change:
   ```bash
   docker compose up -d nginx
   ```
   When renewing certificates later, replace the files in `./certs/` and reload without restarting `webdaemon`:
   ```bash
   docker exec colonizer-nginx nginx -s reload
   ```

---

## 6. Upgrades & Rollbacks (GAMP5)

To upgrade to a new validated release tag:
1. Update `COLONIZER_IMAGE=ghcr.io/elenhinan/colonizer-web:vX.Y.Z` in `.env`.
2. Pull and recreate `webdaemon`:
   ```bash
   docker compose pull webdaemon
   docker compose up -d webdaemon
   ```
   On startup, `webdaemon` automatically syncs the new release's static assets into the shared `static_files` volume for `nginx`, while preserving your persistent configuration in the `config_data` volume.
3. To roll back, set `COLONIZER_IMAGE` back to the previous tag and run `docker compose up -d webdaemon`.
