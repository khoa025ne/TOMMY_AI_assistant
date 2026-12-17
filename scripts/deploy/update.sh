#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: update.sh --expected-active <full_image_id_or_ref> --target-image <image@sha256:64hex> --env-file <path> --backup-dir <dir> [--project tommy] [--compose-file deploy/server/compose.yaml] [--volume tommy_tommy-data] [--state-dir ./state] [--base-url http://127.0.0.1:18010] [--image-var TOMMY_IMAGE] [--ready-timeout 30] [--auto-rollback] [--recover-interrupted] [--dry-run]
Controlled release update state machine (RC3 P0 hardened):
- Fail-closed flock concurrency lock (exits 1 if flock absent or lock held).
- Never swallows docker ps / docker inspect errors.
- Rejects active-release.json if current_image_id does not match running container ImageID.
- Blocks update if prior PENDING_UPDATE / ROLLBACK_FAILED state exists unless --recover-interrupted is explicitly passed.
- Distinguishes known_good_image, previous_successful_image, and failed_candidate_image (never sets failed candidate as rollback target).
- Checks actual tommy.db alembic_version BEFORE and AFTER update; refuses unsafe auto-rollback if schema was already mutated.
- Atomic fsync+os.replace persistence of active-release.json strictly inside lock.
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
RECOVER_INTERRUPTED=0
DRY_RUN=0
HELPER_IMAGE="python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"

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
    --recover-interrupted) RECOVER_INTERRUPTED=1; shift ;;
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

read_live_alembic() {
  docker run --rm -v "${VOLUME}:/source:rw" "${HELPER_IMAGE}" python -c '
import pathlib, sqlite3, sys
db = pathlib.Path("/source/tommy.db")
if not db.is_file():
    print("")
    sys.exit(0)
con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10.0)
try:
    row = con.execute("SELECT version_num FROM alembic_version LIMIT 1").fetchone()
    print(str(row[0]) if row else "")
finally:
    con.close()
'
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

# Fail-closed Docker inspection (NEVER swallow docker compose ps or docker inspect failures)
CID="$(docker compose -p "${PROJECT}" --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" ps -q tommy-api | head -n 1)"
RUNNING_ID=""
if [[ -n "${CID}" ]]; then
  RUNNING_ID="$(docker inspect "${CID}" --format '{{.Image}}')"
fi

PREV_REF=""
PREV_ID=""
PREV_KNOWN_GOOD=""
PREV_KNOWN_GOOD_ID=""
PREV_SCHEMA=""
PREV_STATUS=""
if [[ -f "${ACTIVE_STATE_FILE}" ]]; then
  eval "$(python3 - "${ACTIVE_STATE_FILE}" <<'PY'
import json, shlex, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
for k, var in [
    ("current_image", "PREV_REF"),
    ("current_image_id", "PREV_ID"),
    ("known_good_image", "PREV_KNOWN_GOOD"),
    ("known_good_image_id", "PREV_KNOWN_GOOD_ID"),
    ("current_schema_revision", "PREV_SCHEMA"),
    ("deployment_status", "PREV_STATUS"),
]:
    print(f"{var}={shlex.quote(str(d.get(k) or ''))}")
PY
)"
fi

echo "[update] RunningID=${RUNNING_ID:-none} RecordedRef=${PREV_REF:-none} RecordedID=${PREV_ID:-none} Status=${PREV_STATUS:-none} Expected=${EXPECTED_ACTIVE} Target=${TARGET_IMAGE}"

# 1. Interrupted deployment state guard
if [[ "${PREV_STATUS}" == "PENDING_UPDATE" || "${PREV_STATUS}" == "ROLLBACK_FAILED" ]]; then
  if [[ "${RECOVER_INTERRUPTED}" != "1" ]]; then
    echo "ERROR: Unrecovered interrupted deployment detected (status=${PREV_STATUS}) in ${ACTIVE_STATE_FILE}. Inspect container/schema and pass --recover-interrupted or run rollback.sh." >&2
    exit 1
  fi
  echo "[update] Acknowledged interrupted state (${PREV_STATUS}) via --recover-interrupted; verifying live container identity..."
fi

# 2. Active-state consistency against ACTUAL running container (fail-closed on drift!)
if [[ -n "${RUNNING_ID}" && -n "${PREV_ID}" && "${RUNNING_ID}" != "${PREV_ID}" && "${RECOVER_INTERRUPTED}" != "1" ]]; then
  echo "ERROR: active-release.json drift detected (recorded current_image_id=${PREV_ID} != actual running container ImageID=${RUNNING_ID})!" >&2
  exit 1
fi

# 3. Strict exact match against full running ImageID OR recorded current_image
if [[ -n "${RUNNING_ID}" ]]; then
  if [[ "${EXPECTED_ACTIVE}" != "${RUNNING_ID}" && "${EXPECTED_ACTIVE}" != "${PREV_REF}" ]]; then
    echo "ERROR: Active release mismatch (expected=${EXPECTED_ACTIVE}, running_id=${RUNNING_ID}, recorded=${PREV_REF:-none})" >&2
    exit 1
  fi
elif [[ -n "${PREV_REF}" && "${EXPECTED_ACTIVE}" != "${PREV_REF}" ]]; then
  echo "ERROR: Recorded active release (${PREV_REF}) does not match --expected-active (${EXPECTED_ACTIVE})" >&2
  exit 1
fi

KNOWN_GOOD_REF="${PREV_KNOWN_GOOD:-${PREV_REF:-${EXPECTED_ACTIVE}}}"
KNOWN_GOOD_ID="${PREV_KNOWN_GOOD_ID:-${RUNNING_ID}}"

if [[ "${DRY_RUN}" == "1" ]]; then
  echo "[update][dry-run] Validated lock + immutable digest + active release + container identity. Ready to backup ${VOLUME} and update to ${TARGET_IMAGE}."
  exit 0
fi

# 4. Pre-upgrade backup (lock already held -> pass TOMMY_DEPLOY_LOCK_HELD=1)
TOMMY_DEPLOY_LOCK_HELD=1 bash "${SCRIPT_DIR}/backup.sh" --project "${PROJECT}" --volume "${VOLUME}" --out-dir "${BACKUP_DIR}" --state-dir "${STATE_DIR}"
LATEST_BACKUP="$(ls -1dt "${BACKUP_DIR%/}"/tommy-backup-* | head -n 1)"
ALEMBIC_BEFORE="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("alembic_version") or "")' "${LATEST_BACKUP}/manifest.json")"

# 5. Persist PENDING_UPDATE atomically BEFORE mutating container (never overwrite known_good_image!)
write_state_atomic "${ACTIVE_STATE_FILE}" "$(python3 -c 'import json,sys; print(json.dumps({
  "current_image": sys.argv[1],
  "current_image_id": sys.argv[2],
  "known_good_image": sys.argv[3],
  "known_good_image_id": sys.argv[4],
  "known_good_schema_revision": sys.argv[5] or None,
  "previous_successful_image": sys.argv[3],
  "previous_successful_image_id": sys.argv[4],
  "failed_candidate_image": None,
  "current_schema_revision": sys.argv[5] or None,
  "previous_schema_revision": sys.argv[5] or None,
  "backup_dir": sys.argv[6],
  "smoke_result": "PENDING",
  "deployment_status": "PENDING_UPDATE",
  "pending_update": sys.argv[7],
  "rollback_status": "NONE"
}))' "${PREV_REF:-${EXPECTED_ACTIVE}}" "${RUNNING_ID}" "${KNOWN_GOOD_REF}" "${KNOWN_GOOD_ID}" "${ALEMBIC_BEFORE}" "${LATEST_BACKUP}" "${TARGET_IMAGE}")"

rollback_on_failure() {
  local reason="$1"
  echo "ERROR: Update to ${TARGET_IMAGE} failed (${reason})!" >&2

  # Check whether failed candidate already mutated DB schema!
  local alembic_now=""
  alembic_now="$(read_live_alembic || true)"
  if [[ -n "${ALEMBIC_BEFORE}" && -n "${alembic_now}" && "${alembic_now}" != "${ALEMBIC_BEFORE}" ]]; then
    write_state_atomic "${ACTIVE_STATE_FILE}" "$(python3 -c 'import json,sys; print(json.dumps({
      "current_image": sys.argv[1],
      "current_image_id": sys.argv[2],
      "known_good_image": sys.argv[3],
      "known_good_image_id": sys.argv[4],
      "known_good_schema_revision": sys.argv[5] or None,
      "previous_successful_image": sys.argv[3],
      "previous_successful_image_id": sys.argv[4],
      "failed_candidate_image": sys.argv[6],
      "current_schema_revision": sys.argv[7],
      "previous_schema_revision": sys.argv[5] or None,
      "backup_dir": sys.argv[8],
      "smoke_result": "FAIL",
      "deployment_status": "UPDATE_FAILED",
      "pending_update": sys.argv[6],
      "rollback_status": "BLOCKED_SCHEMA_MIGRATED"
    }))' "${KNOWN_GOOD_REF}" "${KNOWN_GOOD_ID}" "${KNOWN_GOOD_REF}" "${KNOWN_GOOD_ID}" "${ALEMBIC_BEFORE}" "${TARGET_IMAGE}" "${alembic_now}" "${LATEST_BACKUP}")"
    echo "CRITICAL: Post-migration failure detected (schema changed ${ALEMBIC_BEFORE} -> ${alembic_now}). Refusing blind auto-rollback to avoid schema/ledger corruption! Backup preserved at ${LATEST_BACKUP}." >&2
    exit 3
  fi

  if [[ "${AUTO_ROLLBACK}" != "1" ]]; then
    write_state_atomic "${ACTIVE_STATE_FILE}" "$(python3 -c 'import json,sys; print(json.dumps({
      "current_image": sys.argv[1],
      "current_image_id": sys.argv[2],
      "known_good_image": sys.argv[3],
      "known_good_image_id": sys.argv[4],
      "known_good_schema_revision": sys.argv[5] or None,
      "previous_successful_image": sys.argv[3],
      "previous_successful_image_id": sys.argv[4],
      "failed_candidate_image": sys.argv[6],
      "current_schema_revision": sys.argv[5] or None,
      "previous_schema_revision": sys.argv[5] or None,
      "backup_dir": sys.argv[7],
      "smoke_result": "FAIL",
      "deployment_status": "UPDATE_FAILED",
      "pending_update": sys.argv[6],
      "rollback_status": "NOT_REQUESTED"
    }))' "${KNOWN_GOOD_REF}" "${KNOWN_GOOD_ID}" "${KNOWN_GOOD_REF}" "${KNOWN_GOOD_ID}" "${ALEMBIC_BEFORE}" "${TARGET_IMAGE}" "${LATEST_BACKUP}")"
    exit 1
  fi

  if [[ ! "${KNOWN_GOOD_REF}" =~ @sha256:[0-9a-f]{64}$ ]]; then
    echo "ERROR: Cannot auto-rollback — known_good_image is not an immutable digest (${KNOWN_GOOD_REF})" >&2
    exit 2
  fi

  echo "[update] Auto-rolling back to immutable known-good ${KNOWN_GOOD_REF}..." >&2
  if compose_cmd "${KNOWN_GOOD_REF}" up -d tommy-api \
     && wait_for_ready \
     && bash "${SCRIPT_DIR}/smoke-test.sh" --base-url "${BASE_URL}"; then
    local rb_cid rb_id
    rb_cid="$(docker compose -p "${PROJECT}" --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" ps -q tommy-api | head -n 1)"
    rb_id="$(docker inspect "${rb_cid}" --format '{{.Image}}')"
    write_state_atomic "${ACTIVE_STATE_FILE}" "$(python3 -c 'import json,sys; print(json.dumps({
      "current_image": sys.argv[1],
      "current_image_id": sys.argv[2],
      "known_good_image": sys.argv[1],
      "known_good_image_id": sys.argv[2],
      "known_good_schema_revision": sys.argv[4] or None,
      "previous_successful_image": sys.argv[1],
      "previous_successful_image_id": sys.argv[2],
      "failed_candidate_image": sys.argv[3],
      "current_schema_revision": sys.argv[4] or None,
      "previous_schema_revision": sys.argv[4] or None,
      "backup_dir": sys.argv[5],
      "smoke_result": "PASS_AFTER_ROLLBACK",
      "deployment_status": "ROLLED_BACK",
      "pending_update": None,
      "rollback_status": "SUCCESS"
    }))' "${KNOWN_GOOD_REF}" "${rb_id}" "${TARGET_IMAGE}" "${ALEMBIC_BEFORE}" "${LATEST_BACKUP}")"
    echo "[update] Auto-rollback to ${KNOWN_GOOD_REF} SUCCEEDED and passed smoke-test." >&2
    exit 1
  else
    write_state_atomic "${ACTIVE_STATE_FILE}" "$(python3 -c 'import json,sys; print(json.dumps({
      "current_image": sys.argv[1],
      "current_image_id": None,
      "known_good_image": sys.argv[1],
      "known_good_image_id": sys.argv[2],
      "known_good_schema_revision": sys.argv[4] or None,
      "previous_successful_image": sys.argv[1],
      "previous_successful_image_id": sys.argv[2],
      "failed_candidate_image": sys.argv[3],
      "current_schema_revision": sys.argv[4] or None,
      "previous_schema_revision": sys.argv[4] or None,
      "backup_dir": sys.argv[5],
      "smoke_result": "FAIL",
      "deployment_status": "ROLLBACK_FAILED",
      "pending_update": sys.argv[3],
      "rollback_status": "FAILED"
    }))' "${KNOWN_GOOD_REF}" "${KNOWN_GOOD_ID}" "${TARGET_IMAGE}" "${ALEMBIC_BEFORE}" "${LATEST_BACKUP}")"
    echo "CRITICAL: Auto-rollback FAILED! System is NOT READY. Backup preserved at ${LATEST_BACKUP}" >&2
    exit 2
  fi
}

# 6. Pull, start, wait for readiness, smoke test, and verify post-update schema + ImageID
compose_cmd "${TARGET_IMAGE}" pull tommy-api || rollback_on_failure "pull_failed"
compose_cmd "${TARGET_IMAGE}" up -d tommy-api || rollback_on_failure "start_failed"
wait_for_ready || rollback_on_failure "readiness_timeout"
bash "${SCRIPT_DIR}/smoke-test.sh" --base-url "${BASE_URL}" || rollback_on_failure "smoke_failed"

NEW_CID="$(docker compose -p "${PROJECT}" --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" ps -q tommy-api | head -n 1)"
NEW_ID="$(docker inspect "${NEW_CID}" --format '{{.Image}}')"
ALEMBIC_AFTER="$(read_live_alembic)"

write_state_atomic "${ACTIVE_STATE_FILE}" "$(python3 -c 'import json,sys; print(json.dumps({
  "current_image": sys.argv[1],
  "current_image_id": sys.argv[2],
  "known_good_image": sys.argv[1],
  "known_good_image_id": sys.argv[2],
  "known_good_schema_revision": sys.argv[5] or None,
  "previous_successful_image": sys.argv[3] or None,
  "previous_successful_image_id": sys.argv[4] or None,
  "failed_candidate_image": None,
  "current_schema_revision": sys.argv[5] or None,
  "previous_schema_revision": sys.argv[6] or None,
  "backup_dir": sys.argv[7],
  "smoke_result": "PASS",
  "deployment_status": "ACTIVE",
  "pending_update": None,
  "rollback_status": "NONE"
}))' "${TARGET_IMAGE}" "${NEW_ID}" "${KNOWN_GOOD_REF}" "${KNOWN_GOOD_ID}" "${ALEMBIC_AFTER:-${ALEMBIC_BEFORE}}" "${ALEMBIC_BEFORE}" "${LATEST_BACKUP}")"

echo "[update] Updated cleanly to ${TARGET_IMAGE} (ImageID=${NEW_ID}, schema=${ALEMBIC_AFTER:-${ALEMBIC_BEFORE}}) and persisted ${ACTIVE_STATE_FILE}."
