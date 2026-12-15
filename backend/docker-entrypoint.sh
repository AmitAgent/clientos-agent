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
  all)
    # Free tier (Render): API and worker in one container. If either process dies, stop the
    # other and exit non-zero so the platform restarts the container.
    python -m scripts.run_worker &
    WORKER_PID=$!
    uvicorn app.main:create_app --factory --host 0.0.0.0 --port "${PORT:-8000}" \
      --proxy-headers --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}" \
      --workers 1 --no-server-header &
    API_PID=$!
    trap 'kill $WORKER_PID $API_PID 2>/dev/null; wait; exit 0' TERM INT
    while kill -0 "$WORKER_PID" 2>/dev/null && kill -0 "$API_PID" 2>/dev/null; do
      sleep 2
    done
    kill "$WORKER_PID" "$API_PID" 2>/dev/null
    wait
    exit 1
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
