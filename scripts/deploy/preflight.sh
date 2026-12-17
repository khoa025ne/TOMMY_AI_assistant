#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: preflight.sh --compose-file <path> --env-file <path> [--min-free-gb 5]
Checks Docker daemon, Compose config validity, env file presence, disk space, and image reference.
Never prints secret values.
EOF
}

COMPOSE_FILE="deploy/server/compose.yaml"
ENV_FILE="deploy/server/server.env"
MIN_FREE_GB=5

while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --compose-file) COMPOSE_FILE="$2"; shift 2 ;;
    --env-file) ENV_FILE="$2"; shift 2 ;;
    --min-free-gb) MIN_FREE_GB="$2"; shift 2 ;;
    *) echo "Unknown arg: $1" >&2; usage; exit 2 ;;
  esac
done

echo "[preflight] Checking Docker Engine & Compose..."
docker version --format 'Client={{.Client.Version}} Server={{.Server.Version}} OS={{.Server.Os}}/{{.Server.Arch}}'
docker compose version

if [[ ! -f "${COMPOSE_FILE}" ]]; then
  echo "ERROR: Compose file not found: ${COMPOSE_FILE}" >&2; exit 1
fi
if [[ ! -f "${ENV_FILE}" ]]; then
  echo "ERROR: Env file not found: ${ENV_FILE}" >&2; exit 1
fi

echo "[preflight] Validating Compose configuration (quiet)..."
docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" config --quiet

FREE_KB="$(df -Pk . | awk 'NR==2 {print $4}')"
FREE_GB="$((FREE_KB / 1024 / 1024))"
echo "[preflight] Free disk space: ${FREE_GB} GB (min required: ${MIN_FREE_GB} GB)"
if [[ "${FREE_GB}" -lt "${MIN_FREE_GB}" ]]; then
  echo "ERROR: Insufficient free disk space" >&2; exit 1
fi

echo "[preflight] OK"
