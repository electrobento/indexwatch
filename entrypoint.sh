#!/bin/sh
# Make /data writable, then drop privileges. Works whatever owns the volume.
if [ "$(id -u)" = "0" ]; then
  mkdir -p /data
  chown -R 1000:1000 /data 2>/dev/null || true
  exec setpriv --reuid=1000 --regid=1000 --init-groups "$@"
fi
exec "$@"
