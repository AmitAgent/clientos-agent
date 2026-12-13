#!/bin/sh
# 15F: one image, three roles. Anything else is run as a command (for example a script).
set -e
case "$1" in
  api)
    shift
    exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port "${PORT:-8000}" \
      --proxy-headers --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}" \
      --workers "${WEB_CONCURRENCY:-1}" --no-server-header "$@"
    ;;
  worker)
    exec python -m scripts.run_worker
    ;;
  migrate)
    exec alembic upgrade head
    ;;
  backup)
    exec python -m scripts.backup
    ;;
  *)
    exec "$@"
    ;;
esac
