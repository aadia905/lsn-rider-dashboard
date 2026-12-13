#!/usr/bin/env bash
# Writes .env with fresh random secrets. .env is git-ignored: never commit it.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -e .env ]; then
  echo ".env already exists. To start over: docker compose down -v, delete .env, run this again." >&2
  exit 1
fi
umask 077
{
  echo "POSTGRES_PASSWORD=$(openssl rand -hex 24)"
  echo "APP_DB_PASSWORD=$(openssl rand -hex 24)"
  echo "SECRET_KEY=$(openssl rand -hex 32)"
  echo "DATA_ENCRYPTION_KEY=$(openssl rand -base64 32 | tr '+/' '-_')"
} > .env
echo "Wrote .env with new secrets."
