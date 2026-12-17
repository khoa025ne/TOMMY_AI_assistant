# TOMMY FINAL API CONTRACTS (SYNCHRONIZED WITH SOURCE)

- **Repository**: `https://github.com/khoa025ne/TOMMY_AI_assistant` (`tommy/07-integration`)
- **Verified Code Commit SHA**: `a5209f26912f175588b18336189cd55447739546`
- **GitHub Actions CI Run**: `50130474749` (`https://github.com/khoa025ne/TOMMY_AI_assistant/actions/runs/50130474749`)
- **Candidate Image ID**: `sha256:15922cb4da1cb10ad285a795ef12fd9102646434575448b1a66017efa24b5fb5` (`90,112,584 bytes`, Debian 13.8 Trixie, `USER 10001:10001`, `org.opencontainers.image.tommy.schema="0002_integration"`)
- **Archive SHA-256**: `689478aebf78ffe777848b63b056c39532ecf646c0d4a5d695e653b5434d9225` (`registry_digest: null`, `NOT_PUBLISHED`)
- **Artifacts**: `tommy-l2-evidence` (`17151359277`, SHA-256 `886aa6d47013bad2b171d7fa69dc103781a3e14a6f53604502e7eb4ac3a429d7`) · `tommy-api_ci-qa.cyclonedx.json` (`17151024719`, SHA-256 `e427df99fefa568d0fd6f499ba4e2802558baceb92925197a386b1ae9f6a805c`)
- **AI Model & QA Cost**: `pandaka/deepseek-v4.1-flash-1017` · **`0 VNĐ`** (`ai_calls_incurred = 0`)


## 1. Public Proxy Endpoints (`/tommy-api/*` → `http://127.0.0.1:18010/*`, strip `Cookie`, block `/v1/internal/*`)
- `GET /healthz` → `200 {"status":"ok"}` (liveness, no auth).
- `GET /readyz` → `200` (`READY`/`DEGRADED`) hoặc `503` (`BLOCKED` khi storage không ghi được hoặc tồn tại `.tommy-restore-journal`).
- `POST /v1/live/auth/login` → **`403 FORBIDDEN`** trong `server` profile.
- `POST /v1/live/project` (`Authorization: Bearer rg_...`) → `{"project_id":"<uuid>"}` → `200` (thuộc scope) / `400` (UUID sai) / `401` (hết hạn/revoked) / `403` (ngoài quyền).
- `POST /v1/live/ask`, `GET /v1/live/conversations`, `GET /v1/live/status`, `POST /v1/live/auth/logout` (`Authorization: Bearer rg_...`).

## 2. Private Server-to-Server SSO Adapter (VPC nội bộ, `X-Tommy-Internal-Secret`)
- `POST /v1/internal/sso/sessions`
  - **Request**: `{"actor_id":"<uuid,<=128>","display_name":"<str,<=128>","role":"PM|PROJECT_MANAGER|SUP|SUPERVISOR","must_change_password":false,"projects":[{"projectId":"<uuid>","name":"<str>"}],"delegated_access_token":"<jwt>","selected_project_id":null,"ttl_seconds":900}`
  - **Response `200`**: `{"status":"authenticated","session_token":"rg_...","display_name":"...","role":"PM|SUP","projects":[...],"selected_project_id":null,"expires_at":"<UTC-ISO-8601>","quota":{"used_today":0,"daily_limit":...,"remaining":...}}`
  - **Errors**: `400` (`ttl_seconds`/`actor_id`/UUID sai), `401` (sai secret), `403` (`must_change_password=true`, role ngoài PM/SUP, `selected_project_id` ngoài scope), `503` (chưa cấu hình `TOMMY_INTERNAL_SSO_SECRET_FILE`).
- `POST /v1/internal/sso/sessions/revoke` → `{"session_token":"rg_..."}` → `200 {"status":"revoked"|"not_found"}`.
