#!/usr/bin/env bash
# 15G: smoke test a deployed environment. Exits non-zero on the first failure.
#   API_BASE=https://api.staging.example WEB_BASE=https://app.staging.example infra/deploy/smoke.sh
# Optional: SMOKE_EMAIL / SMOKE_PASSWORD (a staging user) to check sign-in and a workspace call.
set -euo pipefail
: "${API_BASE:?}" "${WEB_BASE:?}"
fail() { echo "FAIL: $*" >&2; exit 1; }
check() { # url expected-status
  local code; code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 "$1")"
  [ "$code" = "$2" ] || fail "$1 answered $code, expected $2"
  echo "ok  $1 -> $code"
}
check "${API_BASE}/health" 200
check "${API_BASE}/health/db" 200
check "${API_BASE}/organizations" 401
check "${WEB_BASE}/login" 200
version="$(curl -s --max-time 10 "${API_BASE}/version")"
echo "ok  version ${version}"
headers="$(curl -sI --max-time 10 "${API_BASE}/health")"
echo "$headers" | grep -qi '^x-request-id:' || fail "no X-Request-ID header"
if [ -n "${SMOKE_EMAIL:-}" ] && [ -n "${SMOKE_PASSWORD:-}" ]; then
  token="$(curl -s --max-time 15 -H 'Content-Type: application/json' \
    -d "{\"email\":\"${SMOKE_EMAIL}\",\"password\":\"${SMOKE_PASSWORD}\"}" \
    "${API_BASE}/auth/login" | python3 -c 'import json,sys;print(json.load(sys.stdin)["access_token"])')"
  code="$(curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer ${token}" "${API_BASE}/workspaces/current")"
  [ "$code" = 200 ] || fail "signed-in workspace call answered $code"
  echo "ok  sign-in and workspace"
fi
echo "smoke test passed"
