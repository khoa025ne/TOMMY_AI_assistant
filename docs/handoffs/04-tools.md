# Bàn giao lane 04-tools

**Trạng thái `PARTIAL` vì Git chưa tạo được commit.** Code và gate local hoàn tất trong worktree `04-tools`. Branch `tommy/04-tools`, base và HEAD vẫn là `21b40ea8ddb31e03354a65d56a703b59a8702789`. Sandbox từ chối ghi `F:/FE_web/RoadGuard_Tommy_AI/.git/worktrees/04-tools/index.lock` khi stage 19 path đã kiểm scope. Thay đổi nằm trong worktree, chưa có branch tip mới để 07 lấy. Hợp đồng Tommy `1.0.0`.

## Nối vào lane 07

| Điểm ghép | Constructor và hành vi |
|---|---|
| `CapabilityPort` | `tommy.tools.capabilities.SourceCapabilities(demo=False, routing_demo=False)`. Bật `demo=True` cho hai preset Setup `demo-pm` và `demo-sup` với duy nhất `demo-project`. Routing cần thêm `routing_demo=True`. `verified=false` giữ nghĩa live chưa xác minh. |
| `RoadGuardPort` | `tommy.tools.roadguard.MockRoadGuardRead(transport=None, demo=False, clock=..., max_age=..., timeout_s=...)`. Truyền `demo=True` dùng fixture dựng sẵn. Có thể truyền đúng kiểu `httpx.MockTransport` để mô phỏng lỗi, phân trang và payload. Endpoint GET cố định `/_tommy_demo/read` thuộc mock transport. Adapter giới hạn kích thước, tắt redirect và tắt đọc proxy từ môi trường. |
| `ToolPort` | `tommy.tools.executor.ScopedToolExecutor(context, capabilities, roadguard, routing, route_grant=None, current_context=None, clock=...)`. Dựng mỗi turn và dùng cùng `RequestBudget` cho mọi lời gọi đến instance. `current_context` là callback đồng bộ đọc snapshot trusted hiện hành, trả `None` khi phiên đã bị thu hồi. Cấp callback tại composition để chặn đổi session/revision trong khi chờ. Gọi lại cùng `call_id` và payload dùng chung kết quả. ID mới tính một lượt riêng. |
| `RoutingPort` | `tommy.tools.routing.DisabledRouting(clock=...)` là mặc định. Demo dùng `VerifiedRouteInput(context, query)` do server cấp cho đúng cặp tọa độ, mode và preference, rồi `FixtureRouting(grant, demo=True, clock=...)`. Truyền cùng grant cho executor. Caller không cấp quyền qua tọa độ model trả. |
| `NavigationPort` | `tommy.tools.navigation.ActionRegistry(capabilities, grants=(), clock=...)` nhận `ActionGrant(context, action)` do server phát. Gọi `validate` trước hiển thị và `resolve` khi click với context vừa verify. Resolve trả path preview tương đối trên cùng origin hoặc action copy, kèm `ActionDecision`. Cần giữ grant ở phía server và làm hết hiệu lực theo session/revision. |

Đọc dự án, timeline, queue theo vai trò, khảo sát, gói sửa chữa, hư hỏng và kết quả FIELD. Dữ liệu fixture chỉ xuất nhãn dựng sẵn, trạng thái, số đếm và chứng cứ đã qua kiểm tra. `record_count` cần tập đọc hoàn chỉnh, `observed_count` chỉ đếm trang hiện tại. Trang cuối đọc qua cursor vẫn không đủ để suy tổng. Mốc dữ liệu quá 15 phút được đánh dấu stale theo mặc định. Timeline chiếu các quan hệ phụ thuộc có hai đầu cùng trang, tối đa 40 quan hệ hiển thị, và không tính phần trăm tiến độ. Coverage demo có 2 phần đã upload trên 3 phần theo kế hoạch, trạng thái OP trở về để null. Gói đóng và xác nhận nghiệm thu dùng hai dữ kiện riêng. PM và SUP có nguồn queue khác nhau.

Report chiếu facts từ lần đọc có scope. Draft công việc và bàn giao là plain text DEMO, ghi rõ trường còn thiếu. Handoff chỉ dùng route evidence còn hạn, do đúng executor của turn phát, cùng hồ sơ và session. Routing demo có `walk` và `car`, phân biệt ngắn nhất và nhanh nhất, đơn vị `m` và `s`. `motorcycle`, hình học route và liên kết được xác minh hiện chưa có. Hệ thống chỉ chuẩn bị nội dung để người dùng xem và copy.

## Nguồn và các quyết định tích hợp còn mở

- Đã lập inventory đủ 12 tool IDs, 22 GET tham chiếu, path/query, DTO, quyền, phiên bản, page và error policy. Web snapshot `21c30abb630dbf39c3489a6dcbc5ce55dd9ae4b1` và BE OpenAPI tham chiếu `355e70da`. Hai bản OpenAPI đã đối chiếu theo hash. BE checkout và deployment thực tế chưa xác minh. RC4.1 giữ `PROPOSED`. [Catalog RoadGuard](../../integrations/roadguard/capabilities.yaml)
- BE có thể tái sử dụng danh mục dự án, timeline/reporting, survey plan/task, repair package/item, FIELD task/detail/history/submission và PM defect detail theo locator. `get_pending_tasks` cần chốt cách gom nguồn, participant/entitlement và độ đầy đủ. FIELD dùng `afterId` theo schema tham chiếu dù caller queue tổng quát dùng `cursor`. Timeline tham chiếu ghi coverage partial. Receipt/coverage, phiên bản policy, binding gói–item và provenance cần đến từ dữ liệu có thẩm quyền.
- Caller Web dùng cookie `__Host-RoadGuardSession` và cơ chế renewal theo tài liệu 17_10. GET `/api/v1/auth/web/csrf` cấp token, `X-CSRF-TOKEN` áp dụng cho request cookie-auth thay đổi trạng thái. Chứng cứ ở `src/api/client.ts:11–39`, `src/api/auth.ts:103–142` và `04_Authentication-and-Authorization-Contracts.md:15,21`. OpenAPI liệt kê Bearer hoặc WebSession theo operation. Developer file bearer là luồng riêng.
- Owner có hai hướng delegated identity để đánh giá. Một là Web/BFF xác thực phiên và cấp proof ngắn hạn có audience, actor, project scope và revision. Hai là BE chủ trì luồng on-behalf-of được công bố rõ với quyền đọc tối thiểu. Cả hai cần quy tắc phiên hết hạn/revoke, quyền cấp hồ sơ, egress HTTPS allowlist và deny redirect sai host. Chưa có hợp đồng exchange. Cookie, bearer và CSRF chỉ thuộc tầng xác thực.
- Mapping ghi 34 route theo vai trò, bao gồm /project-timeline cho cả hai role. SUP có route UI hư hỏng nhưng GET detail tham chiếu yêu cầu PM. FE dùng mapping theo source, xác thực context khi hiển thị và click, encode từng tham số và giữ đích cùng origin. Năm element IDs và standalone map chỉ có preview DEMO, locator giao diện thật còn thiếu. Copy dùng clipboard plain text. Prefill giữ `draft_only=true` và chờ người dùng tự thao tác. [Mapping Web](../../integrations/roadguard/navigation.yaml)
- Eligibility giữ unavailable vì GET theo repair item cần cả package và item, trong khi contract hiện chỉ đưa một `EntityRef` và thiếu loại repair item. Routing live cần chốt provider, provenance và quyền sử dụng tọa độ. [Catalog routing](../../integrations/routing/capabilities.yaml), [CR contract](04-tools-change-request.md)

## Kiểm chứng và tái chạy

Cụm RED ban đầu exit 1 do thiếu module catalog, executor và action/routing. RED bổ sung exit 1 cho quan hệ phụ thuộc, SUP queue và biên nhận FIELD trước khi triển khai. Audit độc lập đối chiếu 22 GET, 34 route và đủ 13 screen IDs, 5 element IDs. Skill Khoa đã đọc tại `F:/Fake_admin/Downloads/mobile/FE_Drone_Mobile/.agents/skills/khoa-roadguard-mobile/SKILL.md`, Mineral Flow 02, không khai báo phiên bản, hash `f1f6f1dbb95deef2ab1c0dbf0b49ba8583462b832a3657f1fd7366b0db5d8ce6`.

Chạy từ `04-tools`. Trong sandbox Windows dùng cache riêng dưới `.venv` và khai báo safe.directory cho đúng lệnh Git.

```powershell
$tommyUv = 'F:/FE_web/RoadGuard_Tommy_AI/.tools/bin/uv.exe'
$env:UV_CACHE_DIR = Join-Path (Get-Location) '.venv/.uv-cache'
$env:GIT_CONFIG_COUNT = '1'
$env:GIT_CONFIG_KEY_0 = 'safe.directory'
$env:GIT_CONFIG_VALUE_0 = (Get-Location).Path.Replace('\', '/')
$tommyTestTemp = Join-Path (Get-Location) ('.venv/pytest-full-' + [Guid]::NewGuid().ToString('N'))
& $tommyUv run --locked --offline pytest -o cache_dir=.venv/.pytest-tools tests/tools -q
& $tommyUv run --locked --offline pytest --basetemp $tommyTestTemp -o cache_dir=.venv/.pytest-full -q
& $tommyUv run --locked --offline ruff check --no-cache .
& $tommyUv run --locked --offline mypy --cache-dir .venv/.mypy-tools
& $tommyUv run --locked --offline python scripts/export_contracts.py --check
& $tommyUv run --locked --offline python scripts/check_scope.py 04-tools
git diff --check
```

| Gate | Kết quả |
|---|---|
| Lane pytest | Exit 0, 46 pass, 0 fail/skip. |
| Toàn bộ Python pytest | Exit 0, 69 pass, 0 fail/skip, một cảnh báo deprecation Starlette. Lần đầu exit 1 với 67 pass và hai lỗi quyền temp của Windows. Chạy lại với thư mục riêng dưới `.venv` cho kết quả trên. |
| Ruff và mypy | Cả hai exit 0. Mypy kiểm 28 file nguồn. |
| Schema, scope và diff check | Exit 0. 19 schemas, OpenAPI và registry đồng bộ. Scope xác nhận 19 path đúng lane. |
| Git stage và commit | Stage exit 1, permission denied trên `index.lock`. Commit chưa chạy vì index không ghi được. |
