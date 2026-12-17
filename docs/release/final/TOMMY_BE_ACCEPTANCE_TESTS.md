# TOMMY — BỘ KIỂM THỬ NGHIỆM THU TÍCH HỢP BE ROADGUARD

- **Repository**: `https://github.com/khoa025ne/TOMMY_AI_assistant` (`tommy/07-integration`)
- **Verified Code Commit SHA**: `a5209f26912f175588b18336189cd55447739546`
- **GitHub Actions CI Run**: `50130474749` (`https://github.com/khoa025ne/TOMMY_AI_assistant/actions/runs/50130474749`)
- **Candidate Image ID**: `sha256:15922cb4da1cb10ad285a795ef12fd9102646434575448b1a66017efa24b5fb5` (`90,112,584 bytes`, Debian 13.8 Trixie, `USER 10001:10001`, `org.opencontainers.image.tommy.schema="0002_integration"`)
- **Archive SHA-256**: `689478aebf78ffe777848b63b056c39532ecf646c0d4a5d695e653b5434d9225` (`registry_digest: null`, `NOT_PUBLISHED`)
- **Artifacts**: `tommy-l2-evidence` (`17151359277`, SHA-256 `886aa6d47013bad2b171d7fa69dc103781a3e14a6f53604502e7eb4ac3a429d7`) · `tommy-api_ci-qa.cyclonedx.json` (`17151024719`, SHA-256 `e427df99fefa568d0fd6f499ba4e2802558baceb92925197a386b1ae9f6a805c`)
- **AI Model & QA Cost**: `pandaka/deepseek-v4.1-flash-1017` · **`0 VNĐ`** (`ai_calls_incurred = 0`)


| Test ID | Kịch bản nghiệm thu sau khi BE triển khai `BE-SSO-01` & `BE-RBAC-02` | Kỳ vọng PASS |
|---|---|---|
| **BE-ACC-01** | Đăng nhập RoadGuard web 1 lần (PM), gọi `POST /api/v1/tommy/session` với `Cookie` + `X-CSRF-TOKEN` | `HTTP 200`, `session_token` bắt đầu bằng `rg_`, `role="PM"`, `projects` khớp DB thật, `expires_at` hợp lệ. |
| **BE-ACC-02** | Gọi `POST /api/v1/tommy/session` khi thiếu CSRF hoặc `mustChangePassword=true` hoặc role ngoài PM/SUP | `HTTP 403`, không cấp `session_token`. |
| **BE-ACC-03** | Dùng `session_token` gọi `POST /tommy-api/v1/live/project` với dự án thuộc quyền & dự án ngoài quyền | Dự án thuộc quyền `200`; dự án ngoài quyền `403`. |
| **BE-ACC-04** | Chờ quá `expires_at` hoặc đăng xuất web (gọi `/v1/internal/sso/sessions/revoke`) rồi gọi lại Tommy | `HTTP 401`, không còn dữ liệu cache phiên cũ. |
| **BE-ACC-05** | Thử gọi `/tommy-api/v1/internal/sso/sessions` trực tiếp từ browser qua reverse proxy | `HTTP 403` từ reverse proxy (kênh nội bộ không lộ ra ngoài). |
| **BE-ACC-06** | Hỏi câu hỏi nghiệp vụ thật trên Kênh Đông (quyền upload, số ảnh/video mobile, độ phủ hoàn thành) | Dữ liệu khớp DB thật, phân biệt người được giao vs người upload vs kênh mobile, `0` lỗi rò rỉ alias. |
