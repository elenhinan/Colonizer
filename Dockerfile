# Multi-arch (linux/amd64, linux/arm64) Dockerfile for Colonizer WebDaemon
# Stage 1: Build static frontend assets (Bootstrap, jQuery, Font Awesome, Joystix, Sass)
FROM debian:bookworm-slim AS assets

ARG TARGETARCH

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl wget unzip tar \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build
COPY webdaemon/static /build/webdaemon/static

RUN set -eux; \
    case "${TARGETARCH}" in \
      amd64) SASS_ARCH="linux-x64" ;; \
      arm64) SASS_ARCH="linux-arm64" ;; \
      *) echo "Unsupported TARGETARCH: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    TMP=$(mktemp -d); \
    # Bootstrap 4.6.2
    mkdir -p /build/webdaemon/static/bootstrap; \
    wget -nv -O "$TMP/bootstrap.zip" https://github.com/twbs/bootstrap/archive/v4.6.2.zip; \
    unzip -q "$TMP/bootstrap.zip" -d "$TMP"; \
    cp -r "$TMP/bootstrap-4.6.2/dist/"* /build/webdaemon/static/bootstrap/; \
    cp -r "$TMP/bootstrap-4.6.2/scss" /build/webdaemon/static/bootstrap/; \
    # jQuery 3.7.1
    mkdir -p /build/webdaemon/static/jquery; \
    wget -nv -O /build/webdaemon/static/jquery/jquery.min.js https://code.jquery.com/jquery-3.7.1.min.js; \
    wget -nv -O /build/webdaemon/static/jquery/jquery.js https://code.jquery.com/jquery-3.7.1.js; \
    wget -nv -O /build/webdaemon/static/jquery/jquery.min.map https://code.jquery.com/jquery-3.7.1.min.map; \
    # Font Awesome 5.15.4
    wget -nv -O "$TMP/fontawesome.zip" https://use.fontawesome.com/releases/v5.15.4/fontawesome-free-5.15.4-web.zip; \
    unzip -q "$TMP/fontawesome.zip" -d "$TMP"; \
    rm -rf /build/webdaemon/static/fontawesome; \
    mv "$TMP/fontawesome-free-5.15.4-web" /build/webdaemon/static/fontawesome; \
    # Joystix monospace font
    mkdir -p /build/webdaemon/static/fonts "$TMP/joystix"; \
    wget -nv -O "$TMP/joystix.zip" "https://dl.dafont.com/dl/?f=joystix"; \
    unzip -q "$TMP/joystix.zip" -d "$TMP/joystix"; \
    cp "$(find "$TMP/joystix" -type f -iname '*.otf' | head -n 1)" /build/webdaemon/static/fonts/joystix_monospace.otf; \
    # Dart Sass 1.77.5 & compile theme CSS
    wget -nv -O "$TMP/dart-sass.tar.gz" "https://github.com/sass/dart-sass/releases/download/1.77.5/dart-sass-1.77.5-${SASS_ARCH}.tar.gz"; \
    tar -xzf "$TMP/dart-sass.tar.gz" -C "$TMP"; \
    cd /build/webdaemon/static; \
    "$TMP/dart-sass/sass" scss/bs_theme.scss css/bootstrap_themed.css; \
    rm -rf "$TMP"

# Stage 2: Runtime image (Debian 12 / Python 3.12 slim)
FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SETTLEPLATE_CONFIG=production \
    REDIS_HOST=redis \
    REDIS_PORT=6379

# Install system dependencies & Microsoft ODBC Driver 18 for SQL Server (amd64 + arm64)
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
      ca-certificates curl gnupg libgl1 libglib2.0-0 unixodbc unixodbc-dev odbcinst cifs-utils sudo; \
    mkdir -p /usr/share/keyrings; \
    { \
      curl -fsSL https://packages.microsoft.com/keys/microsoft.asc | gpg --dearmor; \
      curl -fsSL https://packages.microsoft.com/keys/microsoft-2025.asc | gpg --dearmor; \
    } > /usr/share/keyrings/microsoft-prod.gpg; \
    curl -fsSL https://packages.microsoft.com/config/debian/12/prod.list > /etc/apt/sources.list.d/mssql-release.list; \
    apt-get update; \
    ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql18; \
    apt-get purge -y --auto-remove curl gnupg; \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python dependencies
COPY webdaemon/requirements.txt /app/webdaemon/requirements.txt
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r /app/webdaemon/requirements.txt

# Copy application source & compiled static assets
COPY settings.py /app/settings.py
COPY webdaemon /app/webdaemon
COPY --from=assets /build/webdaemon/static /app/webdaemon/static
COPY hwlayer/__init__.py hwlayer/client.py /app/hwlayer/
COPY models /app/models
COPY config/default.json /app/config/default.json
COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh
COPY install/usr/local/sbin/colonizer-mount-smb /usr/local/sbin/colonizer-mount-smb
COPY install/etc/sudoers.d/colonizer-smb /etc/sudoers.d/colonizer-smb

# Run as unprivileged user
RUN useradd --create-home --shell /usr/sbin/nologin colonizer \
    && mkdir -p /app/config /mnt/data /src/static \
    && chmod +x /usr/local/bin/entrypoint.sh /usr/local/sbin/colonizer-mount-smb \
    && chown root:root /usr/local/sbin/colonizer-mount-smb /etc/sudoers.d/colonizer-smb \
    && chmod 440 /etc/sudoers.d/colonizer-smb \
    && chmod -R a+rX /app/webdaemon/static \
    && chown -R colonizer:colonizer /app /mnt/data /src/static

USER colonizer

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/login', timeout=3)" || exit 1

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "4", "--max-requests", "200", "--max-requests-jitter", "50", "webdaemon:app"]
