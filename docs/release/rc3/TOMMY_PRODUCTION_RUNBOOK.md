# TOMMY RC3 — PRODUCTION RUNBOOK (OPTION A: STANDALONE DOCKER COMPOSE)

- **Candidate Commit SHA**: `9e0c6e903b1d06b62a668d46dd4cc9292449533b` · **CI Run**: `50119796466`
- **Verified Image ID**: `sha256:144f3e7e2d3fdf61d9d868af774cc719788e604f1ecf4fb1dfd497e83b60e17e`
- **Archive SHA-256**: `41e40702a3c44578ccbf904497d7626724a7925cefbb36af81a1a72fc6942fd3`
- **Registry Status**: `NOT_PUBLISHED` (`VPC_NOT_DEPLOYED`)

## 1. Yêu cầu hạ tầng tối thiểu (Linux VPC `linux/amd64`)
- OS: Linux `x86_64`, Docker Engine `>= 24.x` (đã test `29.4.2`), Docker Compose v2/v5 (`v5.1.3`), `flock`, `curl`, `python3`.
- Tài nguyên khuyến nghị: `2 vCPU`, `2 GiB RAM` (đo thực tế idle `71.5 MiB`, tải `72.1 MiB`), `10 GiB` ổ đĩa trống cho volume dữ liệu + backup.
- Secret files (sở hữu bởi UID/GID `10001:10001`, quyền `chmod 400`):
  - `/opt/tommy/secrets/xah_api_key` (`TOMMY_XAH_API_KEY_FILE`)
  - `/opt/tommy/secrets/internal_sso_secret` (`TOMMY_INTERNAL_SSO_SECRET_FILE`)

## 2. Quy trình cài đặt lần đầu (sau khi Leader duyệt digest)
1. Đặt `deploy/server/compose.yaml` và `deploy/server/server.env` (`chmod 600`) tại `/opt/tommy`, cấu hình `TOMMY_IMAGE=<private-registry>/tommy-api@sha256:<approved-digest>` (tuyệt đối không dùng `:latest`).
2. Kiểm tra trước triển khai:
   ```bash
   bash scripts/deploy/preflight.sh --compose-file deploy/server/compose.yaml --env-file deploy/server/server.env
   ```
3. Khởi chạy & smoke test (`0 VNĐ` AI spend):
   ```bash
   bash scripts/deploy/deploy.sh --compose-file deploy/server/compose.yaml --env-file deploy/server/server.env --backup-dir /opt/tommy/backups
   ```
4. Bật reverse proxy (xem `deploy/server/proxy.example.conf`): chuyển tiếp `/tommy-api/*` → `http://127.0.0.1:18010/*`, xóa header `Cookie`, trả **`403` cho `/tommy-api/v1/internal/*`**.

## 3. Nâng cấp (Update), Rollback & Xử lý sự cố
- **Nâng cấp có kiểm soát**:
  ```bash
  bash scripts/deploy/update.sh \
    --expected-active <current_image_id_or_digest> \
    --target-image <private-registry>/tommy-api@sha256:<new_digest> \
    --env-file deploy/server/server.env \
    --backup-dir /opt/tommy/backups \
    --state-dir /opt/tommy/state \
    --auto-rollback
  ```
  - Nếu lỗi trước migration: tự động rollback về `known_good_image`, chạy lại `smoke-test.sh` và lưu `ROLLED_BACK`.
  - Nếu lỗi sau khi schema đã thay đổi (`exit 3`, `BLOCKED_SCHEMA_MIGRATED`): **dừng fail-closed**, không rollback mù và không tự ghi đè sổ cái AI; Leader kiểm tra schema + đối soát chi tiêu AI trước khi quyết định.
- **Rollback thủ công**:
  ```bash
  bash scripts/deploy/rollback.sh --env-file deploy/server/server.env --state-dir /opt/tommy/state
  ```
- **Sao lưu & Khôi phục**:
  - Backup (Online SQLite Backup API, an toàn với WAL): `bash scripts/deploy/backup.sh --project tommy --volume tommy_tommy-data --out-dir /opt/tommy/backups --state-dir /opt/tommy/state`
  - Restore (bắt buộc dừng `tommy-api` trước): `bash scripts/deploy/restore.sh --backup-dir <dir> --target-volume tommy_tommy-data --allow-overwrite --state-dir /opt/tommy/state`
  - Phục hồi sau sự cố mất điện/`SIGKILL` khi đang restore (`/readyz` trả `503 BLOCKED` với `restore_journal_pending=true`):
    ```bash
    bash scripts/deploy/restore.sh --target-volume tommy_tommy-data --recover --state-dir /opt/tommy/state
    ```
  - **Cấm tuyệt đối**: `docker compose down -v`, `docker volume prune`, hoặc dùng `--allow-ledger-regression` khi chưa ghi biên bản đối soát chi tiêu AI.
