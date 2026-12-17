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
