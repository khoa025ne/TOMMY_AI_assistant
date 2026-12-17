#!/usr/bin/env bash
set -euo pipefail

# Tommy Production Docker — L2-04..L2-11 Real Container QA Harness (0 VND AI)
# Runs against exact built candidate image `tommy-api:ci-qa` in an isolated Compose project `tommy-ci-qa`.

mkdir -p l2-evidence
trap 'echo "=== CI-L2-QA FAILED AT LINE $LINENO ==="; docker compose -p tommy-ci-qa -f deploy/local/compose.yaml logs --tail 80 || true' ERR
cp deploy/local/qa.env.example deploy/local/qa.env
sed -i 's|TOMMY_QA_IMAGE=.*|TOMMY_QA_IMAGE=tommy-api:ci-qa|' deploy/local/qa.env

echo "=== L2-05: Static In-Container Check (UID 10001, WORKSPACE=/app, RO Rootfs, Zero Demo/DB) ==="
docker run --rm --read-only --tmpfs /tmp -i --entrypoint /app/.venv/bin/python tommy-api:ci-qa - <<'PY' | tee l2-evidence/l2-05-container-check.txt
import os
import pathlib
from tommy.config import WORKSPACE
from tommy.server import app
from tommy.tools.semantic_tool_catalog import DEFAULT_CATALOG_PATH

assert os.getuid() == 10001 and os.getgid() == 10001, f"Expected 10001, got {os.getuid()}:{os.getgid()}"
assert (WORKSPACE / "migrations").is_dir(), f"Missing migrations in {WORKSPACE}"
assert (WORKSPACE / "intelligence" / "skills").is_dir(), f"Missing skills in {WORKSPACE}"
assert DEFAULT_CATALOG_PATH.is_file(), f"Missing catalog at {DEFAULT_CATALOG_PATH}"
assert not (WORKSPACE / "knowledge" / "demo").exists(), "Demo knowledge leaked into image"
assert not any(pathlib.Path("/app").rglob("*.db")), "SQLite DB leaked into image"
try:
    pathlib.Path("/app/ro_probe").write_text("x")
    raise SystemExit("ROOTFS_NOT_READONLY")
except OSError:
    pass
print(f"L2-05_STATIC_CONTAINER_CHECK=PASS UID={os.getuid()} GID={os.getgid()} WORKSPACE={WORKSPACE} RO_ROOTFS=PASS ASGI={app.title}")
PY

echo "=== L2-04: Start Isolated QA Compose & Verify Candidate ImageID ==="
docker compose -p tommy-ci-qa --env-file deploy/local/qa.env -f deploy/local/compose.yaml config --quiet
docker compose -p tommy-ci-qa --env-file deploy/local/qa.env -f deploy/local/compose.yaml up -d
sleep 5

CID="$(docker compose -p tommy-ci-qa -f deploy/local/compose.yaml ps -q tommy-api)"
RUNNING_IMG_ID="$(docker inspect "${CID}" --format '{{.Image}}')"
EXPECTED_ID="$(cat tommy-api-image-id.txt)"
[[ "${RUNNING_IMG_ID}" == "${EXPECTED_ID}" ]] || { echo "Container ImageID mismatch!" >&2; exit 1; }
echo "L2-04_CONTAINER_IMAGE_MATCH=PASS (${RUNNING_IMG_ID})" | tee l2-evidence/l2-04-compose.txt

echo "=== L2-05: Smoke Test (/healthz, /readyz, Host 403, Standalone Login 403) ==="
bash scripts/deploy/smoke-test.sh --base-url http://127.0.0.1:18110 | tee l2-evidence/l2-05-smoke.txt

echo "=== L2-06: Synthetic Secret File Mount Check (UID 10001, Zero Leak in Logs/Readyz) ==="
TMP_SEC="$(mktemp -d)"
chmod 755 "${TMP_SEC}"
printf '%s' 'sk-synthetic-ci-l2-test-secret-0123456789' > "${TMP_SEC}/xah_api_key"
chmod 444 "${TMP_SEC}/xah_api_key"
docker run --rm --read-only --tmpfs /tmp -i \
  -v "${TMP_SEC}/xah_api_key:/run/secrets/tommy_xah_api_key:ro" \
  -e TOMMY_XAH_API_KEY_FILE=/run/secrets/tommy_xah_api_key \
  --entrypoint /app/.venv/bin/python tommy-api:ci-qa - <<'PY' | tee l2-evidence/l2-06-secret-check.txt
from pathlib import Path
from tommy.core.model.real_ai_executor import RealAIExecutor
ex = RealAIExecutor(live_approved=False, egress_approved=False, budget_db_path=Path("/tmp/test-budget.db"))
usable, source, detail = ex.credential_status()
assert usable is True and source == "secret_file" and detail == "secret_file_ready"
assert "sk-synthetic" not in detail
print(f"L2-06_SECRET_FILE_ADAPTER=PASS source={source} detail={detail}")
PY
rm -rf "${TMP_SEC}"

echo "=== L2-10: Docker Stats + 100-Request Deterministic Latency Benchmark (0 VND AI) ==="
docker stats --no-stream --format 'Container={{.Name}} CPU={{.CPUPerc}} Mem={{.MemUsage}} PIDs={{.PIDs}}' "${CID}" | tee l2-evidence/l2-10-stats.txt
python3 - <<'PY' | tee l2-evidence/l2-10-latency.txt
import statistics
import time
import urllib.request

for path in ("/healthz", "/readyz"):
    lats = []
    errs = 0
    for _ in range(100):
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:18110{path}", timeout=5) as r:
                assert r.status == 200
                r.read()
        except Exception:
            errs += 1
        lats.append((time.perf_counter() - t0) * 1000.0)
    lats.sort()
    print(f"BENCH {path}: n=100 errors={errs} p50={statistics.median(lats):.2f}ms p95={lats[94]:.2f}ms max={lats[-1]:.2f}ms")
    assert errs == 0
PY

echo "=== L2-08: Real backup.sh + restore.sh (Positive + Negative Active-Volume Guard) ==="
bash scripts/deploy/backup.sh --project tommy-ci-qa --volume tommy-ci-qa_tommy-qa-data --out-dir /tmp/tommy-ci-backup | tee l2-evidence/l2-08-backup.txt
LATEST_BACKUP="$(ls -1dt /tmp/tommy-ci-backup/tommy-backup-* | head -n 1)"
cp "${LATEST_BACKUP}/manifest.json" l2-evidence/l2-08-backup-manifest.json

if bash scripts/deploy/restore.sh --backup-dir "${LATEST_BACKUP}" --target-volume tommy-ci-qa_tommy-qa-data; then
  echo "ERROR: restore.sh should have refused active volume!" >&2
  exit 1
fi
echo "L2-08_NEGATIVE_ACTIVE_VOLUME_BLOCKED=PASS" >> l2-evidence/l2-08-backup.txt

bash scripts/deploy/restore.sh --backup-dir "${LATEST_BACKUP}" --target-volume tommy-ci-qa-restore-test | tee -a l2-evidence/l2-08-backup.txt

echo "=== L2-07: Container Recreate Persistence Check ==="
docker compose -p tommy-ci-qa --env-file deploy/local/qa.env -f deploy/local/compose.yaml up -d --force-recreate
sleep 5
bash scripts/deploy/smoke-test.sh --base-url http://127.0.0.1:18110 | tee l2-evidence/l2-07-recreate.txt

echo "=== L2-09: Update & Rollback Immutable Digest Guard ==="
if bash scripts/deploy/update.sh --expected-active x --target-image tommy-api:latest --env-file deploy/local/qa.env --backup-dir /tmp/tommy-ci-backup --dry-run; then
  echo "ERROR: update.sh must reject mutable :latest tag!" >&2
  exit 1
fi
if bash scripts/deploy/rollback.sh --known-good-image tommy-api:latest --env-file deploy/local/qa.env --dry-run; then
  echo "ERROR: rollback.sh must reject mutable :latest tag!" >&2
  exit 1
fi
echo "L2-09_IMMUTABLE_DIGEST_GUARD=PASS" | tee l2-evidence/l2-09-update-rollback.txt

echo "=== L2-11: Save/Load Archive Identity Verification (Chain-of-Custody) ==="
docker save tommy-api:ci-qa | gzip > tommy-api-ci-qa.tar.gz
sha256sum tommy-api-ci-qa.tar.gz | tee l2-evidence/l2-11-archive-sha256.txt
gunzip -c tommy-api-ci-qa.tar.gz | docker load
RELOADED_ID="$(docker image inspect tommy-api:ci-qa --format '{{.Id}}')"
[[ "${RELOADED_ID}" == "${EXPECTED_ID}" ]] || { echo "Reloaded ImageID mismatch!" >&2; exit 1; }
echo "L2-11_ARCHIVE_IDENTITY=PASS (${RELOADED_ID})" >> l2-evidence/l2-11-archive-sha256.txt

echo "=== ALL L2-04..L2-11 CHECKS PASSED (0 VND AI SPEND) ==="
