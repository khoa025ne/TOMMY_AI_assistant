#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: update.sh --expected-active <digest_or_id> --target-image <image@sha256:64hex> --env-file <path> --backup-dir <dir> [--state-dir /opt/tommy/state] [--compose-file deploy/server/compose.yaml] [--volume tommy_tommy-data] [--auto-rollback] [--dry-run]
Controlled release update with flock concurrency lock, immutable digest enforcement,
pre-upgrade backup, persistent active-release.json state, and smoke-gate failure recovery.
EOF
}

EXPECTED_ACTIVE=""
TARGET_IMAGE=""
COMPOSE_FILE="deploy/server/compose.yaml"
ENV_FILE="deploy/server/server.env"
BACKUP_DIR=""
STATE_DIR="./state"
VOLUME="tommy_tommy-data"
BASE_URL="http://127.0.0.1:18010"
AUTO_ROLLBACK=0
DRY_RUN=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --expected-active) EXPECTED_ACTIVE="$2"; shift 2 ;;
    --target-image) TARGET_IMAGE="$2"; shift 2 ;;
    --compose-file) COMPOSE_FILE="$2"; shift 2 ;;
    --env-file) ENV_FILE="$2"; shift 2 ;;
    --backup-dir) BACKUP_DIR="$2"; shift 2 ;;
    --state-dir) STATE_DIR="$2"; shift 2 ;;
    --volume) VOLUME="$2"; shift 2 ;;
    --base-url) BASE_URL="$2"; shift 2 ;;
    --auto-rollback) AUTO_ROLLBACK=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    *) echo "Unknown arg: $1" >&2; usage; exit 2 ;;
  esac
done

if [[ -z "${EXPECTED_ACTIVE}" || -z "${TARGET_IMAGE}" || -z "${BACKUP_DIR}" ]]; then
  echo "ERROR: --expected-active, --target-image, and --backup-dir are required" >&2
  exit 2
fi

# Enforce immutable sha256 digest (reject :latest or mutable tags)
if [[ ! "${TARGET_IMAGE}" =~ @sha256:[0-9a-f]{64}$ ]]; then
  echo "ERROR: --target-image must be pinned by immutable @sha256:<64-hex> digest (got: ${TARGET_IMAGE})" >&2
  exit 2
fi

mkdir -p "${STATE_DIR}"
LOCK_FILE="${STATE_DIR}/tommy-deploy.lock"
if command -v flock >/dev/null 2>&1; then
  exec 9>"${LOCK_FILE}"
  if ! flock -n 9; then
    echo "ERROR: another Tommy update/rollback operation holds ${LOCK_FILE}" >&2
    exit 1
  fi
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ACTIVE_STATE_FILE="${STATE_DIR}/active-release.json"
CURRENT_IMAGE="$(docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" images -q tommy-api | head -n 1 || true)"

echo "[update] Active=${CURRENT_IMAGE:-none} Expected=${EXPECTED_ACTIVE} Target=${TARGET_IMAGE}"
if [[ -n "${CURRENT_IMAGE}" && "${CURRENT_IMAGE}" != "${EXPECTED_ACTIVE}"* ]]; then
  echo "ERROR: Active image (${CURRENT_IMAGE}) does not match --expected-active (${EXPECTED_ACTIVE})" >&2
  exit 1
fi

if [[ "${DRY_RUN}" == "1" ]]; then
  echo "[update][dry-run] Validated digest + expected-active. Would backup ${VOLUME}, pull ${TARGET_IMAGE}, recreate, smoke-test, and update ${ACTIVE_STATE_FILE}."
  exit 0
fi

"${SCRIPT_DIR}/backup.sh" --project tommy --volume "${VOLUME}" --out-dir "${BACKUP_DIR}"
LATEST_BACKUP="$(ls -1dt "${BACKUP_DIR%/}"/tommy-backup-* | head -n 1)"

TOMMY_IMAGE="${TARGET_IMAGE}" docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" pull tommy-api
TOMMY_IMAGE="${TARGET_IMAGE}" docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" up -d tommy-api
sleep 4

if ! "${SCRIPT_DIR}/smoke-test.sh" --base-url "${BASE_URL}"; then
  echo "ERROR: Smoke test FAILED for ${TARGET_IMAGE}!" >&2
  if [[ "${AUTO_ROLLBACK}" == "1" && -f "${ACTIVE_STATE_FILE}" ]]; then
    PREV_IMG="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("active_image",""))' "${ACTIVE_STATE_FILE}" 2>/dev/null || true)"
    if [[ -n "${PREV_IMG}" ]]; then
      echo "[update] Auto-rolling back to ${PREV_IMG}..." >&2
      TOMMY_IMAGE="${PREV_IMG}" docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" up -d tommy-api
    fi
  fi
  echo "Backup snapshot preserved at: ${LATEST_BACKUP}" >&2
  exit 1
fi

PREV_ACTIVE=""
if [[ -f "${ACTIVE_STATE_FILE}" ]]; then
  PREV_ACTIVE="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("active_image",""))' "${ACTIVE_STATE_FILE}" 2>/dev/null || true)"
fi

python3 - "${ACTIVE_STATE_FILE}" "${TARGET_IMAGE}" "${PREV_ACTIVE}" "${LATEST_BACKUP}" <<'PY'
import datetime, json, pathlib, sys
state_file, target, prev, backup_dir = sys.argv[1:5]
alembic_ver = None
mpath = pathlib.Path(backup_dir) / "manifest.json"
if mpath.is_file():
    alembic_ver = json.loads(mpath.read_text(encoding="utf-8")).get("alembic_version")
record = {
    "updated_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    "active_image": target,
    "previous_image": prev or None,
    "last_backup_dir": backup_dir,
    "alembic_version_before_update": alembic_ver,
    "smoke_status": "PASS",
}
pathlib.Path(state_file).write_text(json.dumps(record, indent=2), encoding="utf-8")
PY

echo "[update] Updated cleanly to ${TARGET_IMAGE} and persisted ${ACTIVE_STATE_FILE}."
