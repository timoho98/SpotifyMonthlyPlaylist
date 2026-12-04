#!/bin/sh
# Starts as root only to give /config to PUID:PGID (Unraid: nobody:users),
# then runs the app as that user. Files are created private (umask 077).
set -eu
umask 077

PUID="${PUID:-99}"
PGID="${PGID:-100}"

mkdir -p /config
chown -R "$PUID:$PGID" /config
chmod 700 /config

exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups python -m spotify_monthly
