#!/bin/bash
# Runs once, when the database volume is first created.
set -euo pipefail

# Least-privilege login for the app: owns its own database, nothing else.
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" -v pw="$APP_DB_PASSWORD" <<'SQL'
CREATE ROLE app LOGIN PASSWORD :'pw' NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE DATABASE rider OWNER app;
REVOKE ALL ON DATABASE rider FROM PUBLIC;
SQL

# Self-signed TLS certificate for dev. It never leaves the volume; the app uses sslmode=require.
openssl req -new -x509 -days 825 -nodes -subj "/CN=db" -newkey rsa:2048 \
  -keyout "$PGDATA/server.key" -out "$PGDATA/server.crt" 2>/dev/null
chmod 600 "$PGDATA/server.key"
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" -c "ALTER SYSTEM SET ssl = on;"
