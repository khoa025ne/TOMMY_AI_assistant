# TOMMY RC3 — HỒ SƠ BÀN GIAO TÍCH HỢP ROADGUARD (BE & FE HANDOFF)

- **Tommy Commit SHA**: `9e0c6e903b1d06b62a668d46dd4cc9292449533b` · **CI Run**: `50119796466`
- **FE_Drone_Web Commit SHA**: `aa62a6ed69d369aad00d08a28aa8445e6a5defd1`
- **Trạng thái tích hợp SSO**: **`BLOCKED_BE_SSO`** (phía Tommy & FE đã hoàn thiện contract và adapter; chờ BE RoadGuard triển khai `POST /api/v1/tommy/session`).

## 1. Hợp đồng Server-to-Server đã sẵn sàng trên Tommy (`POST /v1/internal/sso/sessions`)
RoadGuard BE chỉ cần triển khai `POST /api/v1/tommy/session` (nhận `Cookie: WebSession` + `X-CSRF-TOKEN`, body `{}`), xác thực phiên phía server, sau đó gọi nội bộ sang Tommy:

- **Endpoint Tommy**: `POST http://127.0.0.1:18010/v1/internal/sso/sessions` (chỉ qua mạng nội bộ VPC, bị chặn `403` tại reverse proxy `/tommy-api/v1/internal/*`).
- **Header xác thực**: `X-Tommy-Internal-Secret: <shared-secret từ TOMMY_INTERNAL_SSO_SECRET_FILE>` (so sánh `hmac.compare_digest`; trả `503` nếu chưa cấu hình, `401` nếu sai).
- **Request Body từ RoadGuard BE**:
  ```json
  {
    "actor_id": "<user-uuid>",
    "display_name": "<full-name>",
    "role": "PROJECT_MANAGER",
    "must_change_password": false,
    "projects": [{"projectId": "<project-uuid>", "name": "<project-name>"}],
    "delegated_access_token": "<short-lived-read-only-jwt>",
    "selected_project_id": null,
    "ttl_seconds": 900
  }
  ```
- **Response 200 từ Tommy** (khớp 100% schema FE `tommyClient.ts` đang chờ):
  `{ "status": "authenticated", "session_token": "rg_...", "display_name": "...", "role": "PM", "projects": [...], "selected_project_id": null, "expires_at": "...", "quota": { "used_today": 0, "daily_limit": ..., "remaining": ... } }`.
- **Thu hồi khi đăng xuất web**: RoadGuard BE gọi `POST http://127.0.0.1:18010/v1/internal/sso/sessions/revoke` với `{"session_token": "rg_..."}` + `X-Tommy-Internal-Secret` → Tommy thu hồi tức thì và xóa cache phiên.

## 2. Danh sách hạng mục BE RoadGuard cần hoàn tất (Implementation-Ready Tickets)
| Ưu tiên | Hạng mục | Yêu cầu chi tiết | Trạng thái |
|---|---|---|---|
| **P0** | `POST /api/v1/tommy/session` | Xác thực `WebSession` + `X-CSRF-TOKEN`, kiểm tra `mustChangePassword=false`, nạp `role` & `projects` từ DB RoadGuard, gọi `/v1/internal/sso/sessions` của Tommy và trả nguyên response cho FE; thu hồi qua `/revoke` khi logout. | **BLOCKED_BE_SSO** |
| **P0** | Xác minh phân quyền 32 GET chưa rõ role | Xác nhận ma trận quyền chính thức cho `GET /projects/{projectId}/members`, `GET /projects/{projectId}/survey-tasks`, `GET /survey-tasks/{taskId}/datasets` và 29 GET còn lại. Hiện toàn bộ 32 API giữ fail-closed. | **BLOCKED_BE_RBAC** |
| **P0** | Contract nguồn upload & phân trang | Bổ sung `uploadedBy`, `sourceChannel` (`MOBILE`/`WEB`) và metadata phân trang (`totalCount`, `nextCursor`, `hasMore`) cho dataset/media để không suy diễn nhầm người được giao bay thành người upload. | **PENDING_BE** |
| **P1** | Kho tri thức SOP chính thức | Cung cấp bộ tài liệu SOP Hoàng Hải đã duyệt kèm metadata ACL/version để build `knowledge.db` production. | **BLOCKED_KNOWLEDGE** |

## 3. Trạng thái tích hợp Frontend (`FE_Drone_Web`)
- **Đã hoàn tất & kiểm chứng**: `tommyNavigation.test.mjs` (`11/11 PASS`, 24 case Biên bản), `TommyLiveAuthBar` ẩn hoàn toàn ở mode web tích hợp, `DEV_LAB_CHUNKS=0`, không nhúng API key, xử lý `404/405/501` thành chế độ fallback an toàn (local click-to-navigate vẫn chạy, hiển thị rõ trạng thái chờ BE SSO).
