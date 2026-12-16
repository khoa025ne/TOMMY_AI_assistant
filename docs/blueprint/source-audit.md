# Audit nguồn RoadGuard

Baseline 1.0 · đọc 2026-12-16. Phương pháp: git rev-parse/log/status/ls-files và đọc file chỉ định. CURRENT chỉ mô tả nguồn snapshot. VERIFIED_SOURCE xác nhận có route/caller/hợp đồng tĩnh. Runtime BE, Mobile native, môi trường deploy và entitlement thực tế đều NOT_RUN. Hash SHA-256 từng tài liệu ở [source-manifest.json](source-manifest.json).

| Nguồn | Snapshot và trạng thái lúc audit | Phạm vi |
|---|---|---|
| Web dùng làm tham chiếu chính | `F:\FE_web\FE_Drone_Web_landing_merge` · `refactor/compact-status-bars` · `21c30abb630dbf39c3489a6dcbc5ce55dd9ae4b1` · dirty 7 tracked, 2 untracked | CURRENT: route, auth, services, DTO, 17_10 và OpenAPI của checkout. RC4.1 trong docs untracked, quản theo hash. |
| Web gốc | `F:\FE_web\FE_Drone_Web` · `main` · `aa62a6ed69d369aad00d08a28aa8445e6a5defd1` · 71 mục porcelain | CURRENT đồng thời, snapshot khác. Ưu tiên checkout landing vì RC4.1 và source đang làm. Không suy phiên bản deploy. |
| Wave4 | `F:\FE_web\FE_Drone_Web_wave4_integration` · `integration/wave4-main-performance-2026-12-08` · `ec5a784693434a065f1cde448d89b4531393e1c4` · clean | Snapshot so sánh, không là căn cứ Tommy chính. |
| Web RC4.1 nhánh riêng | `F:\FE_web\RC41-ANTI-20261216` · README chỉ ra common snapshot `806dcf7e5f67b50f8fd954464699e2aa9a280aac`. Các HEAD: `77873e0`, `d8d7363`, `eee9959`, `5644f7b` | Các nhánh phát triển song song không chứng minh rollout hoặc BE acceptance. |
| Mobile | `F:\Fake_admin\Downloads\mobile\FE_Drone_Mobile` · `khoa` · `a0f6afed5b404a7ef92220be3d440c35355c0b29` · 5 untracked | CURRENT source Mobile. Parent repo unborn; thư mục HOANGANHVU xác nhận là Kage theo README. |
| RC4.1 FULL | `C:\Users\ADMIN\Downloads\RoadGuard-RC4.1-FULL` · `RG-1214-RC4 / RC4.1-PROPOSED` | PROPOSED: GET guide, WEB/MOBILE CODEX-START + YAML + case, BE spec, B1 và accept. GET và 4 file WEB trùng SHA-256 bản Web untracked. Đọc tại chỗ, không chép. |
| BE tham chiếu | RC4.1 FULL `REFERENCE/openapi.be-355e70da.yaml`, caption BE `355e70da`; Web `docs/contracts/openapi.json` | CURRENT theo tài liệu tham chiếu, deployment UNKNOWN. Checkout BE độc lập: MISSING_SOURCE trong thư mục khảo sát. ZIP Docker handoff chỉ có OpenAPI Web/overrides phù hợp trong các mục tìm theo source. |
| Taste / Skill Khoa | `F:\Fake_admin\Downloads\mobile\FE_Drone_Mobile\.agents\skills\khoa-roadguard-mobile\SKILL.md`, untracked, không khai báo version, nội dung nêu Mineral Flow 02 ngày 13/12, SHA-256 `f1f6f1dbb95deef2ab1c0dbf0b49ba8583462b832a3657f1fd7366b0db5d8ce6`. Tham chiếu thêm `C:\Users\ADMIN\.gemini\config\skills\hoang-hai-design-system\SKILL.md`. | Đọc cục bộ cho hướng thẩm mỹ, không là chứng cứ nghiệp vụ hay runtime prompt. |

## Locator và mức xác nhận

| Trục | Căn cứ | Kết luận |
|---|---|---|
| Route/role Web | `src/App.tsx:119–174,178–230`, `src/components/layout/ProtectedRoute.tsx:21–62` | PM `PROJECT_MANAGER`, SUP `SUPERVISOR`, kiểm login/đổi mật khẩu/role. Route PM/SUP projects/alignment/surveys, PM timeline, SUP cases, proposals và acceptance có source. Quyền route không xác nhận quyền đọc hồ sơ cụ thể. |
| Labels và state | `src/pages/(pm)/RepairProposals.tsx`, `src/pages/(sup)/AcceptanceList.tsx` (đều dirty); `src/pages/(sup)/evidence-closeout/acceptanceLabels.ts`; `src/types/enums.ts` | Nhãn UI và enum cần đối chiếu từng operation, không suy state BE từ nhãn. |
| Web auth | `src/api/client.ts:15–76`, `src/api/auth.ts:3–6,103–142`; `docs/specs/17_10/04_API-Contracts/04_Authentication-and-Authorization-Contracts.md` | Cookie WebSession, GET `/api/v1/auth/web/csrf`, `X-CSRF-TOKEN` cho luồng phù hợp. AGENTS §D mô tả Bearer chung nhưng §F/caller dùng WebSession. Developer bearer file riêng không là quyền Tommy. |
| Danh mục/Q theo scope | `src/api/services/projectService.ts:67,298,359,393–394,483–504`; `src/types/api.generated.ts` | Caller GET projects/members, defects/statistics, repair-packages. Đọc schema, cursor, scope từng request để dùng về sau. Không dùng member-contacts cho Tommy. |
| Survey và evidence | `src/api/services/surveyPlanningService.ts:93,159–177,215`; `src/api/services/acceptanceService.ts:248,308,684,911,1091` | GET survey-plans/tasks, detail và geometry-package; repair item/history/planning. Dùng DTO nguồn đã hash. Không suy RC4.1 coverage hay xuất/đóng gói từ các caller này. |
| Mobile | `app/_layout.tsx:61–75,117–130`; route `(drone)/requests,upload,work-package`, `(crew)/tasks,receiving,sync,field-review`, `(reporter)/report,track,report-supplement`; `src/api/client.ts:241,255,377,459–481` | Role OP/REPAIR_CREW/REPORTER, token/session/retry khác Web; tác động nghiệp vụ gián tiếp. Thiết bị, đồng bộ thực và quyền live chưa xác nhận. |
| Authority 17_10 | `docs/specs/17_10/00_Governance/01_Authority-and-Source-of-Truth.md:7–29`, `02_Business-Workflows/03–08` theo tên file trong manifest | CURRENT về tài liệu, nhiều mốc PARTIAL/NOT_RUN. Xem [business-map](business-map.md) cho quyền và điều kiện theo mốc. |
| Authority RC4.1 | `GET-RC4.1.md:1–17`, `WEB/openapi.yaml:12479`, `MOBILE/openapi.yaml:11750`, `01-BE-SPEC.md` các phần B0–B6, `05-ACCEPTANCE.json:4,3044` | PROPOSED, spec-only. GET có thể trùng path nhưng khác payload. `routes[]`, `latestDraftId`, khóa `policy_in_use`, evidence refs và cặp `projectId/missionId` giữ riêng với hợp đồng 17_10. |

Chạy `python -X utf8 verify.py` của bộ RC4.1 bằng môi trường uv cô lập với openapi-spec-validator 0.7.2 và PyYAML 6.0.5. Exit 0, 347 operation tham chiếu, 42 Web, 33 Mobile, 900 examples, 49 scenarios và kiểm tra tính liên tục A18. Đây là kiểm tra tĩnh tài liệu. Live mapping, auth exchange, hiện trạng dữ liệu, tình trạng OP và chất lượng AI vẫn UNKNOWN.

Không có tài liệu nguồn nguyên bản trong commit. [Evidence tóm tắt](evidence/source-notes.md) và manifest chỉ đọc giúp cả sáu worktree truy vết. Không có dependency runtime vào các đường dẫn nguồn ngoài repo.
