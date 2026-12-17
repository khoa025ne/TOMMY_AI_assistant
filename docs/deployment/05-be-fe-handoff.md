# Tommy Production Docker — BE & FE Handoff Contracts

## 1. Backend RoadGuard Tickets (`BLOCKED_BE_SSO` / Permissions)

| Priority | Contract / Capability | Exact Requirement |
|---|---|---|
| **P0** | `POST /api/v1/tommy/session` | Same-origin endpoint accepting `Cookie: WebSession` + `X-CSRF-TOKEN` (empty body `{}`). BE validates session, user role, `mustChangePassword=false`, and permitted projects; registers short-lived opaque session with Tommy over private server-to-server channel (never exposed via `/tommy-api`) and returns `{ session_token, role, display_name, projects, selected_project_id, expires_at, quota }`. Revoke on web logout. |
| **P0** | Role Verification for 32 Unverified GETs | Confirm official authorization matrix for `GET /api/v1/projects/{projectId}/members`, `GET /api/v1/projects/{projectId}/survey-tasks`, and `GET /api/v1/survey-tasks/{taskId}/datasets`. Until verified, all 32 empty-role GETs remain fail-closed (`catalog_empty_roles_blocked: 32`). |
| **P0** | Media / Upload Source Channel & Pagination | Expose explicit `uploadedBy`, `sourceChannel` (`MOBILE` / `WEB`), and cursor/totalCount pagination so Tommy never infers uploader from assigned operator or mobile count from total count. |
| **P1** | Approved SOP Knowledge Base | Provide versioned, ACL-tagged official Hoàng Hải SOP documents to build production `knowledge.db` (replacing blocked demo corpus). |

## 2. Frontend Integration Verified (`FE_Drone_Web`)
- Clean production build passes (`tsc -b && vite build`, `DEV_LAB_CHUNKS=0`).
- `TommyLiveAuthBar` is completely hidden in integrated web (`VITE_TOMMY_STANDALONE !== 'true'`).
- Manifest-driven click-to-navigate (`tommyNavigation.test.mjs`) passes **11/11** including all **24 Biên bản 17/12/2026 cases**.
- Production reverse proxy must forward `/tommy-api/*` → `http://127.0.0.1:18010/*` (single prefix strip, `Cookie` stripped, `/v1/internal/*` blocked).
