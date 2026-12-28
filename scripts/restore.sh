#!/bin/sh
# Replaces the current database and working files with a backup.
#   scripts/restore.sh 20260314-020000
set -eu
cd "$(dirname "$0")/.."
stamp="${1:?Give the date stamp of the backup, for example 20260314-020000}"
[ -f "backups/db-$stamp.dump" ] && [ -f "backups/files-$stamp.tar.gz" ] || { echo "No complete backup with that stamp in backups/" >&2; exit 1; }
printf 'This replaces everything currently in the portal with the backup from %s. Type RESTORE to continue: ' "$stamp"
read -r answer
[ "$answer" = "RESTORE" ] || { echo "Nothing was changed."; exit 1; }
docker compose stop proxy web worker beat
docker compose up -d --wait db
docker compose exec -T db pg_restore -U examplelegal -d examplelegal --clean --if-exists --single-transaction < "backups/db-$stamp.dump"
docker compose run --rm --no-deps -T --entrypoint sh web -c 'tar -xzf - -C /data' < "backups/files-$stamp.tar.gz"
docker compose up -d --wait
echo "Restored $stamp."
