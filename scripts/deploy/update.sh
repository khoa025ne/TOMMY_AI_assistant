#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: update.sh --expected-active <full_image_id_or_ref> --target-image <image@sha256:64hex> --env-file <path> --backup-dir <dir> [--project tommy] [--compose-file deploy/server/compose.yaml] [--volume tommy_tommy-data] [--state-dir ./state] [--base-url http://127.0.0.1:18010] [--image-var TOMMY_IMAGE] [--auto-rollback] [--dry-run]
Controlled release update (F04/F05 hardened):
- Fail-closed flock concurrency lock (exits 1 if flock absent or lock held).
- Enforces immutable @sha256:<64-hex> digest.
- Reads/writes active-release.json atomically strictly inside lock.
- Pre-upgrade backup via backup.sh (TOMMY_DEPLOY_LOCK_HELD=1, zero nested deadlock).
- Real readiness polling + smoke gate; auto-rollback on pull/start/readiness/smoke failure with post-rollback smoke verification.
EOF
}

EXPECTED_ACTIVE=""
TARGET_IMAGE=""
PROJECT="tommy"
COMPOSE_FILE="deploy/server/compose.yaml"
ENV_FILE="deploy/server/server.env"
BACKUP_DIR=""
STATE_DIR="./state"
VOLUME="tommy_tommy-data"
BASE_URL="http://127.0.0.1:18010"
IMAGE_VAR="TOMMY_IMAGE"
READY_TIMEOUT_SEC=30
AUTO_ROLLBACK=0
DRY_RUN=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --expected-active) EXPECTED_ACTIVE="$2"; shift 2 ;;
    --target-image) TARGET_IMAGE="$2"; shift 2 ;;
    --project) PROJECT="$2"; shift 2 ;;
    --compose-file) COMPOSE_FILE="$2"; shift 2 ;;
    --env-file) ENV_FILE="$2"; shift 2 ;;
    --backup-dir) BACKUP_DIR="$2"; shift 2 ;;
    --state-dir) STATE_DIR="$2"; shift 2 ;;
    --volume) VOLUME="$2"; shift 2 ;;
    --base-url) BASE_URL="$2"; shift 2 ;;
    --image-var) IMAGE_VAR="$2"; shift 2 ;;
    --ready-timeout) READY_TIMEOUT_SEC="$2"; shift 2 ;;
    --auto-rollback) AUTO_ROLLBACK=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    *) echo "Unknown arg: $1" >&2; usage; exit 2 ;;
  esac
done

if [[ -z "${EXPECTED_ACTIVE}" || -z "${TARGET_IMAGE}" || -z "${BACKUP_DIR}" ]]; then
  echo "ERROR: --expected-active, --target-image, and --backup-dir are required" >&2
  exit 2
fi

if [[ ! "${TARGET_IMAGE}" =~ @sha256:[0-9a-f]{64}$ ]]; then
  echo "ERROR: --target-image must be pinned by immutable @sha256:<64-hex> digest (got: ${TARGET_IMAGE})" >&2
  exit 2
fi

# Fail-closed concurrency lock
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

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ACTIVE_STATE_FILE="${STATE_DIR}/active-release.json"

compose_cmd() {
  local img_val="$1"
  shift
  env "${IMAGE_VAR}=${img_val}" docker compose -p "${PROJECT}" --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" "$@"
}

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

write_state_atomic() {
  python3 - "$@" <<'PY'
import datetime, json, os, pathlib, sys
state_file = pathlib.Path(sys.argv[1])
payload = json.loads(sys.argv[2])
payload["timestamp_utc"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
tmp = state_file.with_suffix(f".json.tmp.{os.getpid()}")
with open(tmp, "w", encoding="utf-8") as fh:
    fh.write(json.dumps(payload, indent=2))
    fh.flush()
    os.fsync(fh.fileno())
os.replace(tmp, state_file)
PY
}

# Read current running container identity & active-release.json strictly INSIDE lock
CID="$(docker compose -p "${PROJECT}" --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" ps -q tommy-api | head -n 1 || true)"
RUNNING_ID=""
if [[ -n "${CID}" ]]; then
  RUNNING_ID="$(docker inspect "${CID}" --format '{{.Image}}' || true)"
fi

PREV_REF=""
PREV_ID="${RUNNING_ID}"
PREV_SCHEMA=""
if [[ -f "${ACTIVE_STATE_FILE}" ]]; then
  PREV_REF="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("current_image") or "")' "${ACTIVE_STATE_FILE}")"
  PREV_SCHEMA="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("current_schema_revision") or "")' "${ACTIVE_STATE_FILE}")"
fi

echo "[update] RunningID=${RUNNING_ID:-none} RecordedRef=${PREV_REF:-none} Expected=${EXPECTED_ACTIVE} Target=${TARGET_IMAGE}"

# Strict exact match against full running ImageID OR recorded current_image (never loose prefix or silent empty pass when container runs)
if [[ -n "${RUNNING_ID}" ]]; then
  if [[ "${EXPECTED_ACTIVE}" != "${RUNNING_ID}" && "${EXPECTED_ACTIVE}" != "${PREV_REF}" ]]; then
    echo "ERROR: Active release mismatch (expected=${EXPECTED_ACTIVE}, running_id=${RUNNING_ID}, recorded=${PREV_REF:-none})" >&2
    exit 1
  fi
elif [[ -n "${PREV_REF}" && "${EXPECTED_ACTIVE}" != "${PREV_REF}" ]]; then
  echo "ERROR: Recorded active release (${PREV_REF}) does not match --expected-active (${EXPECTED_ACTIVE})" >&2
  exit 1
fi

if [[ "${DRY_RUN}" == "1" ]]; then
  echo "[update][dry-run] Validated lock + immutable digest + active release. Ready to backup ${VOLUME} and update to ${TARGET_IMAGE}."
  exit 0
fi

# 1. Pre-upgrade backup (lock already held -> pass TOMMY_DEPLOY_LOCK_HELD=1 to prevent deadlock)
TOMMY_DEPLOY_LOCK_HELD=1 "${SCRIPT_DIR}/backup.sh" --project "${PROJECT}" --volume "${VOLUME}" --out-dir "${BACKUP_DIR}" --state-dir "${STATE_DIR}"
LATEST_BACKUP="$(ls -1dt "${BACKUP_DIR%/}"/tommy-backup-* | head -n 1)"
ALEMBIC_BEFORE="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("alembic_version") or "")' "${LATEST_BACKUP}/manifest.json")"

# 2. Persist PENDING_UPDATE state atomically before mutating container
write_state_atomic "${ACTIVE_STATE_FILE}" "$(python3 -c 'import json,sys; print(json.dumps({
  "current_image": sys.argv[1],
  "current_image_id": sys.argv[2],
  "previous_image": sys.argv[1],
  "previous_image_id": sys.argv[2],
  "current_schema_revision": sys.argv[3] or None,
  "previous_schema_revision": sys.argv[3] or None,
  "backup_dir": sys.argv[4],
  "smoke_result": "PENDING",
  "deployment_status": "PENDING_UPDATE",
  "pending_update": sys.argv[5],
  "rollback_status": "NONE"
}))' "${PREV_REF:-${EXPECTED_ACTIVE}}" "${PREV_ID}" "${ALEMBIC_BEFORE}" "${LATEST_BACKUP}" "${TARGET_IMAGE}")"

rollback_on_failure() {
  local reason="$1"
  echo "ERROR: Update to ${TARGET_IMAGE} failed (${reason})!" >&2
  if [[ "${AUTO_ROLLBACK}" != "1" ]]; then
    write_state_atomic "${ACTIVE_STATE_FILE}" "$(python3 -c 'import json,sys; print(json.dumps({
      "current_image": sys.argv[1],
      "current_image_id": sys.argv[2],
      "previous_image": sys.argv[1],
      "previous_image_id": sys.argv[2],
      "current_schema_revision": sys.argv[3] or None,
      "previous_schema_revision": sys.argv[3] or None,
      "backup_dir": sys.argv[4],
      "smoke_result": "FAIL",
      "deployment_status": "UPDATE_FAILED",
      "pending_update": sys.argv[5],
      "rollback_status": "NOT_REQUESTED"
    }))' "${PREV_REF:-${EXPECTED_ACTIVE}}" "${PREV_ID}" "${ALEMBIC_BEFORE}" "${LATEST_BACKUP}" "${TARGET_IMAGE}")"
    exit 1
  fi

  local rb_target="${PREV_REF:-${EXPECTED_ACTIVE}}"
  if [[ ! "${rb_target}" =~ @sha256:[0-9a-f]{64}$ ]]; then
    echo "ERROR: Cannot auto-rollback — previous image is not an immutable digest (${rb_target})" >&2
    exit 2
  fi

  echo "[update] Auto-rolling back to immutable known-good ${rb_target}..." >&2
  if compose_cmd "${rb_target}" up -d tommy-api \
     && wait_for_ready \
     && "${SCRIPT_DIR}/smoke-test.sh" --base-url "${BASE_URL}"; then
    local rb_cid rb_id
    rb_cid="$(docker compose -p "${PROJECT}" --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" ps -q tommy-api | head -n 1 || true)"
    rb_id="$(docker inspect "${rb_cid}" --format '{{.Image}}' || true)"
    write_state_atomic "${ACTIVE_STATE_FILE}" "$(python3 -c 'import json,sys; print(json.dumps({
      "current_image": sys.argv[1],
      "current_image_id": sys.argv[2],
      "previous_image": sys.argv[3],
      "previous_image_id": None,
      "current_schema_revision": sys.argv[4] or None,
      "previous_schema_revision": sys.argv[4] or None,
      "backup_dir": sys.argv[5],
      "smoke_result": "PASS_AFTER_ROLLBACK",
      "deployment_status": "ROLLED_BACK",
      "pending_update": None,
      "rollback_status": "SUCCESS"
    }))' "${rb_target}" "${rb_id}" "${TARGET_IMAGE}" "${ALEMBIC_BEFORE}" "${LATEST_BACKUP}")"
    echo "[update] Auto-rollback to ${rb_target} SUCCEEDED and passed smoke-test." >&2
    exit 1
  else
    write_state_atomic "${ACTIVE_STATE_FILE}" "$(python3 -c 'import json,sys; print(json.dumps({
      "current_image": rb_target if False else sys.argv[1],
      "current_image_id": None,
      "previous_image": sys.argv[2],
      "previous_image_id": None,
      "current_schema_revision": sys.argv[3] or None,
      "previous_schema_revision": sys.argv[3] or None,
      "backup_dir": sys.argv[4],
      "smoke_result": "FAIL",
      "deployment_status": "ROLLBACK_FAILED",
      "pending_update": sys.argv[2],
      "rollback_status": "FAILED"
    }))' "${rb_target}" "${TARGET_IMAGE}" "${ALEMBIC_BEFORE}" "${LATEST_BACKUP}")"
    echo "CRITICAL: Auto-rollback FAILED! System is NOT READY. Backup preserved at ${LATEST_BACKUP}" >&2
    exit 2
  fi
}

# 3. Pull, start, wait for readiness, and smoke test
compose_cmd "${TARGET_IMAGE}" pull tommy-api || rollback_on_failure "pull_failed"
compose_cmd "${TARGET_IMAGE}" up -d tommy-api || rollback_on_failure "start_failed"
wait_for_ready || rollback_on_failure "readiness_timeout"
"${SCRIPT_DIR}/smoke-test.sh" --base-url "${BASE_URL}" || rollback_on_failure "smoke_failed"

NEW_CID="$(docker compose -p "${PROJECT}" --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" ps -q tommy-api | head -n 1)"
NEW_ID="$(docker inspect "${NEW_CID}" --format '{{.Image}}')"

write_state_atomic "${ACTIVE_STATE_FILE}" "$(python3 -c 'import json,sys; print(json.dumps({
  "current_image": sys.argv[1],
  "current_image_id": sys.argv[2],
  "previous_image": sys.argv[3] or None,
  "previous_image_id": sys.argv[4] or None,
  "current_schema_revision": sys.argv[5] or None,
  "previous_schema_revision": sys.argv[6] or None,
  "backup_dir": sys.argv[7],
  "smoke_result": "PASS",
  "deployment_status": "ACTIVE",
  "pending_update": None,
  "rollback_status": "NONE"
}))' "${TARGET_IMAGE}" "${NEW_ID}" "${PREV_REF:-${EXPECTED_ACTIVE}}" "${PREV_ID}" "${ALEMBIC_BEFORE}" "${PREV_SCHEMA:-${ALEMBIC_BEFORE}}" "${LATEST_BACKUP}")"

echo "[update] Updated cleanly to ${TARGET_IMAGE} (ImageID=${NEW_ID}) and persisted ${ACTIVE_STATE_FILE}."
