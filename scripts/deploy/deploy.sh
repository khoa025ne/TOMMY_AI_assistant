#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: deploy.sh --compose-file <path> --env-file <path> --backup-dir <dir> [--dry-run]
Pulls reviewed immutable image digest, backs up volume if present, starts tommy-api, and runs smoke-test.
Never touches RoadGuard BE containers or runs `compose down -v`.
EOF
}

COMPOSE_FILE="deploy/server/compose.yaml"
ENV_FILE="deploy/server/server.env"
BACKUP_DIR=""
DRY_RUN=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --compose-file) COMPOSE_FILE="$2"; shift 2 ;;
    --env-file) ENV_FILE="$2"; shift 2 ;;
    --backup-dir) BACKUP_DIR="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    *) echo "Unknown arg: $1" >&2; usage; exit 2 ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
"${SCRIPT_DIR}/preflight.sh" --compose-file "${COMPOSE_FILE}" --env-file "${ENV_FILE}"

if [[ "${DRY_RUN}" == "1" ]]; then
  echo "[deploy][dry-run] Would pull image, backup (if --backup-dir set), start tommy-api, and run smoke-test."
  exit 0
fi

if [[ -n "${BACKUP_DIR}" ]] && docker volume inspect tommy_tommy-data >/dev/null 2>&1; then
  "${SCRIPT_DIR}/backup.sh" --project tommy --volume tommy_tommy-data --out-dir "${BACKUP_DIR}"
fi

docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" pull tommy-api
docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" up -d tommy-api
sleep 3
"${SCRIPT_DIR}/smoke-test.sh" --base-url "http://127.0.0.1:${TOMMY_HOST_PORT:-18010}"
echo "[deploy] Deployment succeeded."
