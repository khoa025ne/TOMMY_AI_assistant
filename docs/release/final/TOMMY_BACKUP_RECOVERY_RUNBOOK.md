# TOMMY FINAL BACKUP & RECOVERY RUNBOOK

- **Repository**: `https://github.com/khoa025ne/TOMMY_AI_assistant` (`tommy/07-integration`)
- **Verified Code Commit SHA**: `a5209f26912f175588b18336189cd55447739546`
- **GitHub Actions CI Run**: `50130474749` (`https://github.com/khoa025ne/TOMMY_AI_assistant/actions/runs/50130474749`)
- **Candidate Image ID**: `sha256:15922cb4da1cb10ad285a795ef12fd9102646434575448b1a66017efa24b5fb5` (`90,112,584 bytes`, Debian 13.8 Trixie, `USER 10001:10001`, `org.opencontainers.image.tommy.schema="0002_integration"`)
- **Archive SHA-256**: `689478aebf78ffe777848b63b056c39532ecf646c0d4a5d695e653b5434d9225` (`registry_digest: null`, `NOT_PUBLISHED`)
- **Artifacts**: `tommy-l2-evidence` (`17151359277`, SHA-256 `886aa6d47013bad2b171d7fa69dc103781a3e14a6f53604502e7eb4ac3a429d7`) · `tommy-api_ci-qa.cyclonedx.json` (`17151024719`, SHA-256 `e427df99fefa568d0fd6f499ba4e2802558baceb92925197a386b1ae9f6a805c`)
- **AI Model & QA Cost**: `pandaka/deepseek-v4.1-flash-1017` · **`0 VNĐ`** (`ai_calls_incurred = 0`)


1. **Backup (Online SQLite Backup API, an toàn WAL)**:
   ```bash
   bash scripts/deploy/backup.sh --project tommy --volume tommy_tommy-data --out-dir /opt/tommy/backups --state-dir /opt/tommy/state
   ```
   Kiểm tra đủ 4 DB bắt buộc (`tommy.db`, `xah-live-budget.db`, `actor-quota.db`, `live-history.db`), `alembic_version` từ `tommy.db`, `integrity=ok`, `complete=true`.
2. **Restore (bắt buộc dừng `tommy-api` trước)**:
   ```bash
   bash scripts/deploy/restore.sh --backup-dir <backup_dir> --target-volume tommy_tommy-data --allow-overwrite --expected-alembic-version 0002_integration --state-dir /opt/tommy/state
   ```
   - Chặn tự động nếu `xah-live-budget.db` / `model-budget.db` / `actor-quota.db` có khác biệt logical `iterdump()` (bảo vệ tuyệt đối lịch sử chi tiêu AI).
   - Không được dùng volume trống mới để né đối soát sổ cái; Leader phải đối soát chi tiêu trước khi kích hoạt.
3. **Phục hồi sau `SIGKILL` / mất điện giữa chừng**:
   - `server_storage_guard` & `/readyz` (`503 BLOCKED`) chặn khởi động khi tồn tại `.tommy-restore-journal`. Không bao giờ xóa tay thư mục journal.
   - Chạy phục hồi nguyên vẹn thế hệ trước thao tác:
     ```bash
     bash scripts/deploy/restore.sh --recover --backup-dir <existing_dir> --target-volume tommy_tommy-data --state-dir /opt/tommy/state
     ```
4. **Cấm tuyệt đối**: `docker compose down -v`, `docker volume prune`, hoặc sửa tay `active-release.json`.
