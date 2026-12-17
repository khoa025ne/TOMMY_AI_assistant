#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: rollback.sh --known-good-image <image@sha256:64hex> --env-file <path> [--state-dir ./state] [--compose-file deploy/server/compose.yaml] [--base-url http://127.0.0.1:18010] [--dry-run]
Rolls back tommy-api with flock concurrency lock, immutable digest check, schema compatibility warning,
smoke verification, and active-release.json update. Never resets budget ledger automatically.
EOF
}

KNOWN_GOOD=""
COMPOSE_FILE="deploy/server/compose.yaml"
ENV_FILE="deploy/server/server.env"
STATE_DIR="./state"
BASE_URL="http://127.0.0.1:18010"
EXPECTED_ALEMBIC=""
FORCE_SCHEMA_MISMATCH=0
DRY_RUN=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --known-good-image) KNOWN_GOOD="$2"; shift 2 ;;
    --compose-file) COMPOSE_FILE="$2"; shift 2 ;;
    --env-file) ENV_FILE="$2"; shift 2 ;;
    --state-dir) STATE_DIR="$2"; shift 2 ;;
    --base-url) BASE_URL="$2"; shift 2 ;;
    --expected-alembic-version) EXPECTED_ALEMBIC="$2"; shift 2 ;;
    --force-schema-mismatch) FORCE_SCHEMA_MISMATCH=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    *) echo "Unknown arg: $1" >&2; usage; exit 2 ;;
  esac
done

mkdir -p "${STATE_DIR}"
ACTIVE_STATE_FILE="${STATE_DIR}/active-release.json"

if [[ -z "${KNOWN_GOOD}" && -f "${ACTIVE_STATE_FILE}" ]]; then
  KNOWN_GOOD="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("previous_image") or "")' "${ACTIVE_STATE_FILE}")"
fi

if [[ -z "${KNOWN_GOOD}" ]]; then
  echo "ERROR: --known-good-image is required (or previous_image in ${ACTIVE_STATE_FILE})" >&2
  exit 2
fi

if [[ ! "${KNOWN_GOOD}" =~ @sha256:[0-9a-f]{64}$ ]]; then
  echo "ERROR: --known-good-image must be pinned by immutable @sha256:<64-hex> digest (got: ${KNOWN_GOOD})" >&2
  exit 2
fi

LOCK_FILE="${STATE_DIR}/tommy-deploy.lock"
if command -v flock >/dev/null 2>&1; then
  exec 9>"${LOCK_FILE}"
  if ! flock -n 9; then
    echo "ERROR: another Tommy update/rollback operation holds ${LOCK_FILE}" >&2
    exit 1
  fi
fi

if [[ -n "${EXPECTED_ALEMBIC}" && -f "${ACTIVE_STATE_FILE}" ]]; then
  RECORDED_ALEMBIC="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("alembic_version_before_update") or "")' "${ACTIVE_STATE_FILE}")"
  if [[ -n "${RECORDED_ALEMBIC}" && "${RECORDED_ALEMBIC}" != "${EXPECTED_ALEMBIC}" && "${FORCE_SCHEMA_MISMATCH}" != "1" ]]; then
    echo "ERROR: Schema mismatch on rollback (recorded=${RECORDED_ALEMBIC}, expected=${EXPECTED_ALEMBIC}). Restore matching snapshot via restore.sh or pass --force-schema-mismatch." >&2
    exit 1
  fi
fi

if [[ "${DRY_RUN}" == "1" ]]; then
  echo "[rollback][dry-run] Validated digest. Would revert tommy-api to ${KNOWN_GOOD} and run smoke-test."
  exit 0
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOMMY_IMAGE="${KNOWN_GOOD}" docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" up -d tommy-api
sleep 4
"${SCRIPT_DIR}/smoke-test.sh" --base-url "${BASE_URL}"

python3 - "${ACTIVE_STATE_FILE}" "${KNOWN_GOOD}" <<'PY'
import datetime, json, pathlib, sys
state_file, target = sys.argv[1:3]
prev_data = {}
p = pathlib.Path(state_file)
if p.is_file():
    prev_data = json.loads(p.read_text(encoding="utf-8"))
record = {
    "updated_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    "active_image": target,
    "previous_image": prev_data.get("active_image"),
    "last_backup_dir": prev_data.get("last_backup_dir"),
    "rollback_from": prev_data.get("active_image"),
    "smoke_status": "PASS",
}
p.write_text(json.dumps(record, indent=2), encoding="utf-8")
PY

echo "[rollback] Rolled back cleanly to ${KNOWN_GOOD} and updated ${ACTIVE_STATE_FILE}."
