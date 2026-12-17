#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: smoke-test.sh --base-url <http://127.0.0.1:18010>
Runs zero-cost liveness, readiness, untrusted-host rejection, and standalone-login-disabled checks.
EOF
}

BASE_URL="http://127.0.0.1:18010"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --base-url) BASE_URL="${2%/}"; shift 2 ;;
    *) echo "Unknown arg: $1" >&2; usage; exit 2 ;;
  esac
done

echo "[smoke] 1. GET /healthz"
curl -fsS --max-time 5 "${BASE_URL}/healthz" | grep -q '"status":"ok"'

echo "[smoke] 2. GET /readyz"
curl -fsS --max-time 5 "${BASE_URL}/readyz" | grep -q '"deploy_profile":"server"'

echo "[smoke] 3. Untrusted Host must return 403"
CODE_HOST="$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: evil.example.com' "${BASE_URL}/readyz")"
[[ "${CODE_HOST}" == "403" ]] || { echo "FAIL: expected 403 for untrusted Host, got ${CODE_HOST}" >&2; exit 1; }

echo "[smoke] 4. Standalone password login must be blocked (403) in server profile"
CODE_LOGIN="$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' -d '{"email":"x","password":"y"}' "${BASE_URL}/v1/live/auth/login")"
[[ "${CODE_LOGIN}" == "403" ]] || { echo "FAIL: expected 403 for standalone login, got ${CODE_LOGIN}" >&2; exit 1; }

echo "[smoke] ALL CHECKS PASSED (0 VND AI spend)"
