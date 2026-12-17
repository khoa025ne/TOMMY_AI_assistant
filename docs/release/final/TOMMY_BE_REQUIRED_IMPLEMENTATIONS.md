# TOMMY — DANH SÁCH TRIỂN KHAI BẮT BUỘC PHÍA ROADGUARD BE

- **Repository**: `https://github.com/khoa025ne/TOMMY_AI_assistant` (`tommy/07-integration`)
- **Verified Code Commit SHA**: `a5209f26912f175588b18336189cd55447739546`
- **GitHub Actions CI Run**: `50130474749` (`https://github.com/khoa025ne/TOMMY_AI_assistant/actions/runs/50130474749`)
- **Candidate Image ID**: `sha256:15922cb4da1cb10ad285a795ef12fd9102646434575448b1a66017efa24b5fb5` (`90,112,584 bytes`, Debian 13.8 Trixie, `USER 10001:10001`, `org.opencontainers.image.tommy.schema="0002_integration"`)
- **Archive SHA-256**: `689478aebf78ffe777848b63b056c39532ecf646c0d4a5d695e653b5434d9225` (`registry_digest: null`, `NOT_PUBLISHED`)
- **Artifacts**: `tommy-l2-evidence` (`17151359277`, SHA-256 `886aa6d47013bad2b171d7fa69dc103781a3e14a6f53604502e7eb4ac3a429d7`) · `tommy-api_ci-qa.cyclonedx.json` (`17151024719`, SHA-256 `e427df99fefa568d0fd6f499ba4e2802558baceb92925197a386b1ae9f6a805c`)
- **AI Model & QA Cost**: `pandaka/deepseek-v4.1-flash-1017` · **`0 VNĐ`** (`ai_calls_incurred = 0`)


| Priority | Ticket | Endpoint / Scope | Yêu cầu chi tiết | Owner |
|---|---|---|---|---|
| **P0** | **BE-SSO-01** | `POST /api/v1/tommy/session` | Nhận `Cookie: WebSession` + `X-CSRF-TOKEN`, body `{}`. Kiểm phiên server-side, `mustChangePassword=false`, nạp `role` & `projects` từ DB RoadGuard, gọi `POST http://127.0.0.1:18010/v1/internal/sso/sessions` kèm `X-Tommy-Internal-Secret`, trả nguyên response `200` cho FE (no-store). Khi web logout gọi `/v1/internal/sso/sessions/revoke`. Timeout `5s`. | **BE Lead RoadGuard** |
| **P0** | **BE-RBAC-02** | 32/125 GET chưa xác minh role | Cung cấp ma trận phân quyền chính thức (đặc biệt `GET /projects/{projectId}/members`, `GET /projects/{projectId}/survey-tasks`, `GET /survey-tasks/{taskId}/datasets`). Hiện toàn bộ 32 API giữ fail-closed. | **BE Lead + Owner** |
| **P0** | **BE-MEDIA-03** | Dataset / Media metadata & Pagination | Trả tường minh `uploadedBy`, `sourceChannel` (`MOBILE`/`WEB`), `totalCount`, `hasMore`, `nextCursor` để không suy diễn từ `operatorDisplayName` hay `deviceId`. | **BE Lead + BA** |
| **P1** | **BA-SOP-04** | Kho tri thức chính thức | Cung cấp bộ SOP Hoàng Hải đã duyệt kèm `manifest.json` (version, ACL, SHA-256). | **Owner / BA** |
