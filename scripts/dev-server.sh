#!/usr/bin/env bash
# Local UI preview on SQLite with throwaway secrets. Not for real data; Docker is the real setup.
set -euo pipefail
cd "$(dirname "$0")/.."
export FLASK_APP=app SESSION_COOKIE_SECURE=false
DB="${DEV_DB:-dev}"  # DEV_DB=dev-amnet2: a database per branch, so switching branches never breaks one
export DATABASE_URL="sqlite:///$(pwd -W 2>/dev/null || pwd)/$DB.db"  # pwd -W: Windows path under Git Bash
export SECRET_KEY="dev-only-$(printf 'x%.0s' {1..40})"
export DATA_ENCRYPTION_KEY="${DEV_DATA_KEY:-ZGV2LW9ubHkta2V5LWRvLW5vdC11c2UtZm9yLXJlYWw=}"
PY=.venv/Scripts/python; [ -x "$PY" ] || PY=.venv/bin/python
"$PY" -m flask db upgrade  # every start, so new migrations reach an existing dev.db
[ -f "$DB-logins.txt" ] || "$PY" -m flask seed --reset > "$DB-logins.txt"
grep -q "mega@example.com" "$DB-logins.txt" ||
  echo "  mega     mega@example.com           $("$PY" -c 'import secrets; print(secrets.token_urlsafe(12))')" >> "$DB-logins.txt"
export SUPER_OPERATOR_EMAIL=mega@example.com
SUPER_OPERATOR_PASSWORD="$(awk '$2 == "mega@example.com" {print $3}' "$DB-logins.txt")"
export SUPER_OPERATOR_PASSWORD
"$PY" -m flask ensure-super-operator
exec "$PY" -m flask run --port 5050
