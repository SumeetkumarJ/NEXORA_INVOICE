#!/bin/sh
set -e

# Wait for the database when a Postgres URL is configured.
if echo "${DATABASE_URL:-}" | grep -q '^postgres'; then
  python - <<'PY'
import os, time
from urllib.parse import urlparse
import socket
u = urlparse(os.environ["DATABASE_URL"])
for _ in range(60):
    try:
        socket.create_connection((u.hostname, u.port or 5432), timeout=2).close()
        break
    except OSError:
        time.sleep(1)
else:
    raise SystemExit("database did not become reachable")
PY
fi

# Dev convenience only: generate migrations when none are committed yet.
if [ "${NEXORA_AUTO_MAKEMIGRATIONS:-0}" = "1" ]; then
  python manage.py makemigrations --noinput
fi

if [ "${NEXORA_RUN_MIGRATIONS:-1}" = "1" ]; then
  python manage.py migrate --noinput
fi

exec "$@"
