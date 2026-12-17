# TOMMY — ROADGUARD BACKEND INTEGRATION CONTRACT (PHASE E)

- **Tommy Commit SHA**: `dc674dcefac973517dc0396e839b5c4a4d89f1c2` · **CI Run**: `50129225645`
- **Trạng thái tích hợp BE**: **`BLOCKED_BE_SSO`** & **`BLOCKED_BE_RBAC`** (phía Tommy và FE `FE_Drone_Web` đã hoàn thiện consumer contract & server-to-server adapter; chờ BE RoadGuard triển khai).

## 1. Hợp đồng P0 — `POST /api/v1/tommy/session` (RoadGuard BE → Tommy Internal SSO)
- **Từ FE → RoadGuard BE** (same-origin): `POST /api/v1/tommy/session` kèm `Cookie: WebSession`, `X-CSRF-TOKEN`, body `{}`. Không nhận `role`, `userId`, `projectId` hay mật khẩu từ FE.
- **Từ RoadGuard BE → Tommy** (kênh nội bộ VPC, bị chặn `403` trên `/tommy-api/v1/internal/*`):
  - **Register**: `POST http://127.0.0.1:18010/v1/internal/sso/sessions` · Header `X-Tommy-Internal-Secret: <secret từ TOMMY_INTERNAL_SSO_SECRET_FILE>`
  - **Request**: `{ "actor_id": "<uuid>", "display_name": "<name>", "role": "PROJECT_MANAGER"|"SUPERVISOR", "must_change_password": false, "projects": [{"projectId": "<uuid>", "name": "<name>"}], "delegated_access_token": "<short-lived-read-jwt>", "selected_project_id": null, "ttl_seconds": 900 }`
  - **Response `200`** (trả thẳng cho FE): `{ "status": "authenticated", "session_token": "rg_...", "display_name": "...", "role": "PM"|"SUP", "projects": [...], "selected_project_id": null, "expires_at": "<ISO-8601>", "quota": { "used_today": 0, "daily_limit": ..., "remaining": ... } }`
  - **Revoke (khi logout web)**: `POST http://127.0.0.1:18010/v1/internal/sso/sessions/revoke` với `{"session_token": "rg_..."}` + `X-Tommy-Internal-Secret` → xóa phiên & hủy `ScopedContextCache` tức thì.
- **Kiểm chứng nghiệm thu sau khi BE triển khai**: đăng nhập web 1 lần → `POST /api/v1/tommy/session` trả `200` với `rg_...` → `POST /tommy-api/v1/live/project` trả `200` cho dự án thuộc quyền & `403` cho dự án ngoài quyền → web logout gọi `/revoke` → token cũ trả `401`.

## 2. Phân loại đầy đủ 125 GET Endpoint ứng viên (`src/tommy/tools/full_tool_catalog.json`)
| Phân loại | Số lượng | Chi tiết |
|---|---|---|
| **Approved Live Contract** | **8** | `projects`, `overviews`, `summary`, `items`, `timeline`, `defects`, `defect`, `eligibility` (`APPROVED_LIVE_CONTRACT`) |
| **Implemented / Role-Annotated (chưa Live-Verified)** | **85** | `OPENAPI_TEXT` (70) + `BE_RESEARCH_9cfadaa06` (18) trừ 3 mục thiếu role; PM: 90, SUP: 79; phân bổ trên 8 batch groups |
| **Pending Authorization (Empty Roles — Fail-Closed)** | **32** | Giữ chặn cứng `fail-closed` (ưu tiên BE xác minh: `GET /projects/{projectId}/members`, `GET /projects/{projectId}/survey-tasks`, `GET /survey-tasks/{taskId}/datasets`) |
| **Missing Source-Channel / Pagination Contract** | **Ghi nhận** | Media/Dataset cần trường tường minh `uploadedBy`, `sourceChannel` (`MOBILE`/`WEB`), `totalCount`/`nextCursor`/`hasMore` để không suy diễn từ `operatorDisplayName` hay `deviceId` |
| **Mutation / Write Operations** | **0 (Unsupported in V2)** | Cấm tuyệt đối mọi POST/PUT/PATCH/DELETE nghiệp vụ trong V2 |
