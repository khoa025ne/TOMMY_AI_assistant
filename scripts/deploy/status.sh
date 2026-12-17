#!/usr/bin/env bash
set -euo pipefail

COMPOSE_FILE="${1:-deploy/server/compose.yaml}"
ENV_FILE="${2:-deploy/server/server.env}"
BASE_URL="${3:-http://127.0.0.1:18010}"

docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" ps
echo "--- /healthz ---"
curl -fsS --max-time 3 "${BASE_URL}/healthz" || echo "UNREACHABLE"
echo ""
echo "--- /readyz ---"
curl -fsS --max-time 3 "${BASE_URL}/readyz" || echo "UNREACHABLE"
echo ""
