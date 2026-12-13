#!/usr/bin/env bash
# Local UI preview on SQLite with throwaway secrets. Not for real data; Docker is the real setup.
set -euo pipefail
cd "$(dirname "$0")/.."
export FLASK_APP=app SESSION_COOKIE_SECURE=false
export DATABASE_URL="sqlite:///$(pwd -W 2>/dev/null || pwd)/dev.db"  # pwd -W: Windows path under Git Bash
export SECRET_KEY="dev-only-$(printf 'x%.0s' {1..40})"
export DATA_ENCRYPTION_KEY="${DEV_DATA_KEY:-ZGV2LW9ubHkta2V5LWRvLW5vdC11c2UtZm9yLXJlYWw=}"
PY=.venv/Scripts/python; [ -x "$PY" ] || PY=.venv/bin/python
if [ ! -f dev.db ]; then
  "$PY" -m flask db upgrade
  "$PY" -m flask seed > dev-logins.txt
fi
exec "$PY" -m flask run --port 5050
