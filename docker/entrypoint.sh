#!/bin/sh
set -eu

if [ -d /src/static ] && [ -w /src/static ]; then
    find /src/static -mindepth 1 -delete
    cp -a /app/webdaemon/static/. /src/static/
fi

CONFIG_NAME="${SETTLEPLATE_CONFIG:-production}"
if [ -d /app/config ] && [ -w /app/config ]; then
    if [ ! -f "/app/config/${CONFIG_NAME}.json" ] && [ -f /app/config/default.json ]; then
        cp /app/config/default.json "/app/config/${CONFIG_NAME}.json"
    fi
fi

exec "$@"
