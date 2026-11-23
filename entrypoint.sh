#!/bin/sh
set -e
mkdir -p /data
chown -R 10001:10001 /data
chmod 700 /data
exec gosu 10001:10001 python -u /app/app.py
