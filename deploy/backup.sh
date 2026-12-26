#!/bin/sh
# One dump at start-up, then one every night at 02:00 UTC. "sh backup.sh once" makes a single dump.
set -eu

dump() {
  stamp=$(date -u +%Y%m%d-%H%M%S)
  # Write under a temporary name, so a half-finished dump never looks complete.
  pg_dump -Fc -f "/backups/.partial-$stamp" && mv "/backups/.partial-$stamp" "/backups/db-$stamp.dump"
  tar -czf "/backups/.partial-files" -C /app-data . && mv "/backups/.partial-files" "/backups/files-$stamp.tar.gz"
  find /backups -maxdepth 1 \( -name 'db-*.dump' -o -name 'files-*.tar.gz' \) -mtime "+$KEEP_DAYS" -delete
  echo "Backup $stamp finished"
}

dump
[ "${1:-}" = "once" ] && exit 0
while true; do
  now=$(date -u +%s)
  next=$(( (now / 86400) * 86400 + 7200 ))
  [ "$next" -le "$now" ] && next=$((next + 86400))
  sleep $((next - now))
  dump || echo "Backup failed" >&2
done
