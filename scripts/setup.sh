#!/bin/sh
# Creates .env with random secrets. Never touches an existing file.
set -eu
cd "$(dirname "$0")/.."
if [ -e .env ]; then
  echo ".env already exists, so nothing was changed." >&2
  exit 1
fi
random() { head -c 48 /dev/urandom | base64 | tr -d '+/=\n' | cut -c1-"$1"; }
umask 077
sed -e "s|^SECRET_KEY=.*|SECRET_KEY=$(random 60)|" \
    -e "s|^FIELD_ENCRYPTION_KEYS=.*|FIELD_ENCRYPTION_KEYS=$(random 48)|" \
    -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$(random 40)|" .env.example > .env
echo "Created .env. Fill in the domain, administrator, email, Twilio and Dropbox lines, then run: docker compose up -d --build"
