# Tommy Production Docker — Leader Runbook (Option A: Standalone Compose)

> **Status**: `STATIC_READY` · `VPC_NOT_DEPLOYED` · `BLOCKED_DOCKER_DAEMON` (local Windows host) · `BLOCKED_BE_SSO` · `BLOCKED_KNOWLEDGE`
> **Never** deploy mutable `:latest` tags. Always deploy a reviewed immutable `@sha256:...` digest.
> **Never** run `docker compose down -v` or reset SQLite budget ledgers.

## 1. Leader Preflight Checklist (Fill Before First Install)

| Item | Value (Leader Fills) |
|---|---|
| Host OS / Kernel / Arch | `TBD` (target `linux/amd64`) |
| Available CPU / RAM / Free Disk | `TBD` (recommended start: `2 vCPU`, `2 GB RAM`, `10 GB disk`) |
| Docker Engine / Compose Version | `TBD` |
| Active RoadGuard BE Release SHA | `TBD` |
| Reverse Proxy Topology | Host loopback `127.0.0.1:18010` (see `deploy/server/proxy.example.conf`) |
| Private Registry & Pull Credentials | `TBD` (`ghcr.io/<org>/tommy-api@sha256:...`) |
| Secret File Path & Owner | `/opt/tommy/secrets/xah_api_key` (`chown 10001:10001`, `chmod 400`) |
| BE SSO Contract Ready? | `BLOCKED_BE_SSO` (`POST /api/v1/tommy/session` pending BE) |

## 2. First Install (On Approved Linux VPC)

1. Prepare `/opt/tommy` with `deploy/server/compose.yaml`, `deploy/server/server.env` (`chmod 600`), and `deploy/server/secrets/xah_api_key` (`chown 10001:10001`, `chmod 400`).
2. Run preflight:
   ```bash
   bash scripts/deploy/preflight.sh --compose-file deploy/server/compose.yaml --env-file deploy/server/server.env
   ```
3. Deploy & smoke test (0 VND AI spend):
   ```bash
   bash scripts/deploy/deploy.sh --compose-file deploy/server/compose.yaml --env-file deploy/server/server.env --backup-dir /opt/tommy/backups
   ```
4. Enable the `/tommy-api/` reverse proxy rule (see `deploy/server/proxy.example.conf`) — ensure `/tommy-api/v1/internal/*` returns `403` publicly and `/api/v1/*` remains untouched for RoadGuard BE.

## 3. Controlled Update & Rollback

- **Update** (verifies active digest, backs up SQLite volume via online backup API, pulls target digest, starts, smoke-tests):
  ```bash
  bash scripts/deploy/update.sh \
    --expected-active <current_id> \
    --target-image ghcr.io/<org>/tommy-api@sha256:<new_digest> \
    --env-file deploy/server/server.env \
    --backup-dir /opt/tommy/backups
  ```
- **Rollback**:
  ```bash
  bash scripts/deploy/rollback.sh \
    --known-good-image ghcr.io/<org>/tommy-api@sha256:<prev_digest> \
    --env-file deploy/server/server.env
  ```
  - If an incompatible schema migration occurred, quiesce `tommy-api`, restore via `scripts/deploy/restore.sh --backup-dir <dir> --target-volume tommy_tommy-data --allow-overwrite`, and **reconcile any AI spend incurred after the snapshot** before re-enabling paid model calls.

## 4. Fallback Modes
- **BE SSO unavailable (`404/405/501`)**: FE hides secondary password login, stays fully functional, Tommy offers RBAC-verified click-to-navigate and clearly states SSO is pending BE.
- **No approved KB**: Live workflow guidance returns `knowledge_unavailable` (demo corpus is strictly blocked in `server` profile).
- **LLM key absent / cap reached**: `/readyz` reports `DEGRADED`, deterministic local capabilities continue operating with `0 VND` spend.

### RC3 candidate: maintenance / recovery interlocks (requires new Linux CI)

- Close ingress and quiesce users/jobs before update, backup intended for
  multi-database consistency, or restore. All processes sharing the volume must
  participate in the storage lock; older images do not, so keep them stopped
  until recovery completes. Do not mount the volume with an unmanaged writer.
- RC3 server holds a shared storage lock for its lifetime; restore uses the
  exclusive lock plus the host deployment lock. If an interrupted journal exists,
  do not start the service. Run `restore.sh --recover --backup-dir <existing-dir>
  --target-volume <volume> --state-dir <same-state-dir>` with all containers
  stopped. Recovery restores the entire pre-operation file set (including WAL/SHM)
  before releasing the journal. Never delete a journal manually. A legacy
  .restore_staging_* directory requires manual review.
- Existing-volume restore refuses any budget/quota database logical differences.
  Do not use a fresh alternate volume to bypass this; Leader must reconcile
  authoritative spend/reservations/usage before activating restored data.
- Enrollment requires running the same immutable labeled image first. RC3
  requires a schema label matching the actual tommy.db revision and only supports
  same-schema release changes. A target with a different schema needs a separate
  reviewed migration and recovery procedure. Keep ingress closed during startup.
- Update stops service before backup, records pending state before mutation, binds
  to actual container ID and volume, and validates schema and protected ledger
  fingerprints before and after. Failed candidate is recorded separately.
- If the controller is interrupted, run rollback.sh --recover with the same
  project, compose, env, state-dir, and volume. It refuses a changed schema or
  ledger. A failed recovery requires operator investigation and separate
  reconciliation; never use --force-schema-mismatch, restore blindly, or edit
  active-release.json merely to pass the gate.
- Keep one canonical state-dir per project/volume. No registry publication or
  production deployment until risk and independent review gates are approved.
