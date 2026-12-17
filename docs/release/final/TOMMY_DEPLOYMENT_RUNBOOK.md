# TOMMY FINAL DEPLOYMENT RUNBOOK (LINUX VPC — OPTION A)

- **Repository**: `https://github.com/khoa025ne/TOMMY_AI_assistant` (`tommy/07-integration`)
- **Verified Code Commit SHA**: `a5209f26912f175588b18336189cd55447739546`
- **GitHub Actions CI Run**: `50130474749` (`https://github.com/khoa025ne/TOMMY_AI_assistant/actions/runs/50130474749`)
- **Candidate Image ID**: `sha256:15922cb4da1cb10ad285a795ef12fd9102646434575448b1a66017efa24b5fb5` (`90,112,584 bytes`, Debian 13.8 Trixie, `USER 10001:10001`, `org.opencontainers.image.tommy.schema="0002_integration"`)
- **Archive SHA-256**: `689478aebf78ffe777848b63b056c39532ecf646c0d4a5d695e653b5434d9225` (`registry_digest: null`, `NOT_PUBLISHED`)
- **Artifacts**: `tommy-l2-evidence` (`17151359277`, SHA-256 `886aa6d47013bad2b171d7fa69dc103781a3e14a6f53604502e7eb4ac3a429d7`) · `tommy-api_ci-qa.cyclonedx.json` (`17151024719`, SHA-256 `e427df99fefa568d0fd6f499ba4e2802558baceb92925197a386b1ae9f6a805c`)
- **AI Model & QA Cost**: `pandaka/deepseek-v4.1-flash-1017` · **`0 VNĐ`** (`ai_calls_incurred = 0`)


1. **Chuẩn bị VPC (`linux/amd64`)**: `2 vCPU`, `2 GiB RAM`, `10 GiB disk`, Docker Engine `>=24`, Compose v2/v5, `flock`, `curl`, `python3`.
2. **Cấp secret files** (`chown 10001:10001`, `chmod 400`): `/opt/tommy/secrets/xah_api_key` (`TOMMY_XAH_API_KEY_FILE`) và `/opt/tommy/secrets/internal_sso_secret` (`TOMMY_INTERNAL_SSO_SECRET_FILE`).
3. **Preflight & Deploy** (chỉ dùng immutable `@sha256:...` digest đã Leader duyệt, cấm `:latest`):
   ```bash
   bash scripts/deploy/preflight.sh --compose-file deploy/server/compose.yaml --env-file deploy/server/server.env
   bash scripts/deploy/deploy.sh --compose-file deploy/server/compose.yaml --env-file deploy/server/server.env --backup-dir /opt/tommy/backups
   ```
4. **Reverse Proxy**: chuyển `/tommy-api/*` → `http://127.0.0.1:18010/*`, xóa `Cookie`, trả **`403` cho `/tommy-api/v1/internal/*`**.
5. **Update / Rollback** (chạy trong cửa sổ bảo trì qua `release_control.py`, same-schema `org.opencontainers.image.tommy.schema="0002_integration"`):
   ```bash
   bash scripts/deploy/update.sh --expected-active <current_digest> --target-image <new_digest> --env-file deploy/server/server.env --backup-dir /opt/tommy/backups --state-dir /opt/tommy/state --auto-rollback
   bash scripts/deploy/rollback.sh --env-file deploy/server/server.env --state-dir /opt/tommy/state
   ```
   Nếu gián đoạn controller: `bash scripts/deploy/rollback.sh --recover --env-file deploy/server/server.env --state-dir /opt/tommy/state --volume tommy_tommy-data`.
