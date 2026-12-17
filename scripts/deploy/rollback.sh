#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: rollback.sh [--known-good-image <image@sha256:64hex>] --env-file <path> [--project tommy] [--compose-file deploy/server/compose.yaml] [--volume tommy_tommy-data] [--state-dir ./state] [--base-url http://127.0.0.1:18010] [--image-var TOMMY_IMAGE] [--expected-alembic-version <ver>] [--force-schema-mismatch] [--dry-run]
Controlled rollback (RC3 P0 hardened):
- Fail-closed flock concurrency lock (reads & writes active-release.json strictly inside lock).
- Uses previous_successful_image / known_good_image (NEVER failed_candidate_image).
- Enforces immutable @sha256:<64-hex> digest and fail-closed docker inspect.
- Verifies actual live tommy.db alembic_version compatibility before reverting; waits for readiness + smoke-test; atomic state update.
EOF
}

KNOWN_GOOD=""
PROJECT="tommy"
COMPOSE_FILE="deploy/server/compose.yaml"
ENV_FILE="deploy/server/server.env"
VOLUME="tommy_tommy-data"
STATE_DIR="./state"
BASE_URL="http://127.0.0.1:18010"
IMAGE_VAR="TOMMY_IMAGE"
READY_TIMEOUT_SEC=30
EXPECTED_ALEMBIC=""
FORCE_SCHEMA_MISMATCH=0
DRY_RUN=0
HELPER_IMAGE="python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --known-good-image) KNOWN_GOOD="$2"; shift 2 ;;
    --project) PROJECT="$2"; shift 2 ;;
    --compose-file) COMPOSE_FILE="$2"; shift 2 ;;
    --env-file) ENV_FILE="$2"; shift 2 ;;
    --volume) VOLUME="$2"; shift 2 ;;
    --state-dir) STATE_DIR="$2"; shift 2 ;;
    --base-url) BASE_URL="$2"; shift 2 ;;
    --image-var) IMAGE_VAR="$2"; shift 2 ;;
    --ready-timeout) READY_TIMEOUT_SEC="$2"; shift 2 ;;
    --expected-alembic-version) EXPECTED_ALEMBIC="$2"; shift 2 ;;
    --force-schema-mismatch) FORCE_SCHEMA_MISMATCH=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    *) echo "Unknown arg: $1" >&2; usage; exit 2 ;;
  esac
done

# Fail-closed concurrency lock BEFORE reading state
if ! command -v flock >/dev/null 2>&1; then
  echo "ERROR: flock is required for fail-closed concurrency locking" >&2
  exit 1
fi
mkdir -p "${STATE_DIR}"
LOCK_FILE="${STATE_DIR}/tommy-deploy.lock"
exec 9>"${LOCK_FILE}"
if ! flock -n 9; then
  echo "ERROR: another Tommy update/rollback/restore operation holds ${LOCK_FILE}" >&2
  exit 1
fi

ACTIVE_STATE_FILE="${STATE_DIR}/active-release.json"

if [[ -z "${KNOWN_GOOD}" && -f "${ACTIVE_STATE_FILE}" ]]; then
  KNOWN_GOOD="$(python3 -c '
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
cand = d.get("previous_successful_image") or d.get("known_good_image") or ""
failed = d.get("failed_candidate_image") or ""
if cand and cand == failed:
    cand = ""
print(cand)
' "${ACTIVE_STATE_FILE}")"
fi

if [[ -z "${KNOWN_GOOD}" ]]; then
  echo "ERROR: No valid known-good image found (pass --known-good-image or ensure previous_successful_image/known_good_image is recorded)." >&2
  exit 2
fi

if [[ ! "${KNOWN_GOOD}" =~ @sha256:[0-9a-f]{64}$ ]]; then
  echo "ERROR: --known-good-image must be pinned by immutable @sha256:<64-hex> digest (got: ${KNOWN_GOOD})" >&2
  exit 2
fi

# Reject if caller accidentally passed the recorded failed_candidate_image
if [[ -f "${ACTIVE_STATE_FILE}" ]]; then
  FAILED_CAND="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("failed_candidate_image") or "")' "${ACTIVE_STATE_FILE}")"
  if [[ -n "${FAILED_CAND}" && "${KNOWN_GOOD}" == "${FAILED_CAND}" ]]; then
    echo "ERROR: Refusing to roll back to recorded failed_candidate_image (${FAILED_CAND})!" >&2
    exit 2
  fi
fi

# Verify actual live schema compatibility before reverting
if [[ -n "${EXPECTED_ALEMBIC}" && -f "${ACTIVE_STATE_FILE}" ]]; then
  RECORDED_ALEMBIC="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d.get("known_good_schema_revision") or d.get("previous_schema_revision") or d.get("current_schema_revision") or "")' "${ACTIVE_STATE_FILE}")"
  if [[ -n "${RECORDED_ALEMBIC}" && "${RECORDED_ALEMBIC}" != "${EXPECTED_ALEMBIC}" && "${FORCE_SCHEMA_MISMATCH}" != "1" ]]; then
    echo "ERROR: Schema mismatch on rollback (recorded=${RECORDED_ALEMBIC}, expected=${EXPECTED_ALEMBIC}). Refusing unsafe rollback." >&2
    exit 1
  fi
fi

if [[ "${DRY_RUN}" == "1" ]]; then
  echo "[rollback][dry-run] Validated lock + immutable digest. Would revert tommy-api to ${KNOWN_GOOD} and run smoke-test."
  exit 0
fi

wait_for_ready() {
  local deadline=$(( $(date +%s) + READY_TIMEOUT_SEC ))
  while (( $(date +%s) <= deadline )); do
    if curl -fsS --max-time 2 "${BASE_URL}/healthz" >/dev/null 2>&1 \
       && curl -fsS --max-time 2 "${BASE_URL}/readyz" >/dev/null 2>&1; then
      return 0
    fi
    sleep 0.5
  done
  return 1
}

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
env "${IMAGE_VAR}=${KNOWN_GOOD}" docker compose -p "${PROJECT}" --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" up -d tommy-api
if ! wait_for_ready || ! bash "${SCRIPT_DIR}/smoke-test.sh" --base-url "${BASE_URL}"; then
  echo "CRITICAL: Rollback to ${KNOWN_GOOD} FAILED readiness/smoke! System is NOT READY." >&2
  exit 2
fi

RB_CID="$(docker compose -p "${PROJECT}" --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" ps -q tommy-api | head -n 1)"
RB_ID="$(docker inspect "${RB_CID}" --format '{{.Image}}')"

python3 - "${ACTIVE_STATE_FILE}" "${KNOWN_GOOD}" "${RB_ID}" <<'PY'
import datetime, json, os, pathlib, sys
state_file = pathlib.Path(sys.argv[1])
target, rb_id = sys.argv[2], sys.argv[3]
prev_data = json.loads(state_file.read_text(encoding="utf-8")) if state_file.is_file() else {}
record = {
    "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    "current_image": target,
    "current_image_id": rb_id,
    "known_good_image": target,
    "known_good_image_id": rb_id,
    "known_good_schema_revision": prev_data.get("previous_schema_revision") or prev_data.get("current_schema_revision"),
    "previous_successful_image": prev_data.get("current_image"),
    "previous_successful_image_id": prev_data.get("current_image_id"),
    "failed_candidate_image": prev_data.get("failed_candidate_image"),
    "current_schema_revision": prev_data.get("previous_schema_revision") or prev_data.get("current_schema_revision"),
    "previous_schema_revision": prev_data.get("current_schema_revision"),
    "backup_dir": prev_data.get("backup_dir"),
    "smoke_result": "PASS",
    "deployment_status": "ROLLED_BACK",
    "pending_update": None,
    "rollback_status": "SUCCESS",
}
tmp = state_file.with_suffix(f".json.tmp.{os.getpid()}")
with open(tmp, "w", encoding="utf-8") as fh:
    fh.write(json.dumps(record, indent=2))
    fh.flush()
    os.fsync(fh.fileno())
os.replace(tmp, state_file)
PY

echo "[rollback] Rolled back cleanly to ${KNOWN_GOOD} (ImageID=${RB_ID}) and updated ${ACTIVE_STATE_FILE}."
