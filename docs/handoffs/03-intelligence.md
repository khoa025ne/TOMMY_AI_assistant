# Bàn giao Tommy 03-intelligence

**PARTIAL**. Triển khai và gate offline đã hoàn tất. Commit local bị chặn khi stage.

Worktree `03-intelligence`, branch `tommy/03-intelligence`, base và HEAD `21b40ea8ddb31e03354a65d56a703b59a8702789`. Toàn bộ thay đổi ở worktree. SHA commit mới truy bằng `git rev-parse tommy/03-intelligence` sau khi có commit.

## Phạm vi và điểm ghép

| Tệp | Interface và kết quả |
|---|---|
| `src/tommy/intelligence/registry.py`, `intelligence/rules/index.yaml`, `intelligence/skills/index.yaml`, `intelligence/prompts/` | `PolicyRegistry.load(workspace: Path)` kiểm 20 rules, 26 skills, version, refs, trùng khóa/ID, chu trình và ngân sách prompt khi khởi tạo. `instructions_for(skill_ids)` ráp system prompt và tối đa 3 skill fragments, tổng tối đa 3.600 byte UTF-8 kể cả hướng dẫn bổ sung. System prompt hiện 1.158 byte. SHA policy `1.0.0:9af7e3f3253434abf89d7977c01e7d75eaa644b4821e4706828b07bc359cbd42`. Hash được tính từ assets và hai chỉ mục đóng băng, chuẩn hóa LF. |
| `src/tommy/intelligence/planner.py`, `samples.py` | `PolicyPlanner(registry, capabilities=None)` đáp ứng `IntelligencePort.plan(verified, message, mode)`. `samples_for(actor, mode)` chọn sample ID và label theo role/mode. `SkillPlan.exact_action` có dạng `navigate:<ScreenId>` khi context và navigation capability hợp lệ. 01/07 chuyển hint thành action qua resolver 04 và validate trước khi phát/click. `parse_routing_query(message)` trả `RoutingQuery` cho format tọa độ tường minh. Core dùng cùng parser khi dựng tool arguments. |
| `src/tommy/intelligence/guide.py`, `intelligence/workflows/` | `load_guide_courses(directory)` và `CourseGuide(courses, verifier=None, action_resolver=None, clock=…)` triển khai `GuidePort`. `course_for` tra theo role và provenance. `resume` khởi tạo lại tiến độ khi version đổi. `completed_step_ids` chỉ chiếu các receipt còn được attestation vào `GuideView`. Persistence qua `GuideProgressStore` có optimistic revision ở 01/07. |
| `src/tommy/intelligence/templates.py` | `render_report`, `render_handoff(HandoffContent(...))`, `render_error(SafeError)` nhận dữ kiện đã được boundary kiểm. Báo cáo giữ số 0 thật, phần thiếu, as-of và nguồn. Bàn giao cần route evidence phù hợp trước khi thêm quãng đường hoặc thời gian. |
| `tests/intelligence/`, `docs/plans/03-intelligence.md` | Test INT-01 đến INT-10, negative cases, fixture PM/SUP, kế hoạch lane và kết quả. |

### Skill đã đăng ký và phạm vi thực thi

| Nhóm | Số skill | Hành vi trong baseline |
|---|---:|---|
| Foundation | 5 | Xử lý intent/context, thiếu chứng cứ và format ở local. Retrieval cần source được duyệt và capability. |
| Training | 4 | Mẫu GUIDE theo role, metadata khóa unavailable và giải thích Mobile tĩnh. Điều hướng cần resolver. Tiến độ được kiểm bằng fixture DEMO riêng. |
| Operations | 8 | Tạo kế hoạch đọc tối thiểu theo ngữ cảnh. Tool chỉ được chọn khi capability riêng của actor đã cấu hình, xác minh, available và đúng provenance. |
| Productivity | 5 | Khớp lệnh UI, format báo cáo và bàn giao. Dữ liệu báo cáo, bản nháp theo tool và GIS cần capability tương ứng. GIS cần tọa độ, phương tiện và ưu tiên. |
| System | 4 | Guard, allowlist và hướng dẫn fallback cục bộ. Core quản reserve attempt, retry và cancellation. |

Catalog Setup có 49 tham chiếu `research_only` và cờ ingest runtime tắt. Khi `needs_retrieval=true`, `source_ids` mang allowlist đã lọc role và applicability. Khi cờ tắt, đây là locator tham chiếu cho audit, chỉ dùng như bằng chứng sau khi được duyệt và xác minh. 07 cần áp dụng ràng buộc nguồn trước khi retrieval. Xem [CR-03](03-intelligence-change-request.md).

### Course và nguồn

| Course | Module từ snapshot CURRENT | Trạng thái |
|---|---|---|
| `pm-onboarding` | Dự án, tim tuyến, survey, báo cáo/AI, Defect, Fast Track, NORMAL, Crew, PM hậu kiểm và timeline. | Production unavailable. Fixture PM kiểm tạo bước, nhánh song song, prerequisite và receipt. |
| `sup-onboarding` | Dự án/tuyến, survey, báo cáo/AI, xác minh, Fast Track informational, SUP review NORMAL, Crew, nghiệm thu và timeline. | Production unavailable. Fixture SUP kiểm role/provenance và resume. |

Route/caller và WF02–08 là chứng cứ snapshot. WF07 ghi PARTIAL, Phase 2A NOT_RUN. Còn thiếu checkout BE độc lập, quyền theo hồ sơ, ánh xạ navigation và attestation cho predicate hoàn thành. Tài liệu RC4.1 mang nhãn PROPOSED. Upload, đồng bộ offline và Reporter cung cấp tín hiệu gián tiếp. Việc OP đã về, vị trí và trạng thái nghiệp vụ cần chứng cứ riêng. [Nguồn workflow](../../intelligence/workflows/source-notes.md).

Guide verifier cần xác thực receipt theo actor, session, project/entity, predicate, provenance và course version. Bằng chứng mới phải cùng scope/revision hiện tại. Khi resume, verifier đánh giá lại receipt trước khi chiếu completed IDs. 07 cần giữ test fixtures ngoài cấu hình production.

## Kết quả offline

| Lệnh | Kết quả |
|---|---|
| `uv run --locked --offline pytest tests/intelligence -q -p no:cacheprovider --basetemp $laneTmp` | Exit 0, 34 pass / 0 fail / 0 skip. |
| `uv run --locked --offline pytest -q -p no:cacheprovider --basetemp $suiteTmp` | Exit 0, 57 pass / 0 fail / 0 skip. Một cảnh báo deprecation Starlette TestClient sẵn có. |
| `uv run --locked --offline ruff check . --no-cache`, `uv run --locked --offline mypy`, `uv run --locked --offline python scripts/export_contracts.py --check` | Cả ba exit 0. Mypy kiểm 24 file. Contract 1.0.0 đồng bộ 19 schemas, OpenAPI và registry. |
| `uv run --locked --offline python scripts/check_scope.py 03-intelligence` | Exit 0, đúng 20 path theo policy của tag. |
| `git diff --check` và `git diff --no-index --check` đối với 19 file mới | Pass, không có lỗi whitespace trong 20 path bàn giao. |
| `git add --` với danh sách 20 path | Exit 128. Sandbox từ chối tạo `F:/FE_web/RoadGuard_Tommy_AI/.git/worktrees/03-intelligence/index.lock`. Index rỗng, HEAD ở baseline. |

RED đã thấy trên registry/planner khi module còn thiếu. GUIDE scaffold ghi exit 1 với 4 fail / 6 pass do chưa chọn step. Các ca planner bổ sung về scope, tọa độ mơ hồ và giới hạn report ghi 4 fail. Review phát hiện proposal, registry withdrawal và mệnh lệnh duyệt, sau đó thêm regression và sửa trước gate cuối. Một lượt test trung gian vướng quyền trên thư mục temp mặc định Windows. Gate cuối dùng đường dẫn temp riêng dưới cache uv của worktree.

Python 3.12.10 và uv 0.9.18 tại `F:/FE_web/RoadGuard_Tommy_AI/.tools/bin/uv.exe`. Khi không có `uv` trên PATH, gọi binary này. Dùng `$laneTmp` và `$suiteTmp` là hai đường dẫn mới riêng mỗi lượt chạy. Git trong sandbox dùng `safe.directory` chỉ trong process cho worktree đã xác minh. Bài test lane dùng capability, receipt và dữ kiện tổng hợp. Model quality và adapter live giữ `NOT_RUN`.

Superpowers dùng cho phát triển. Một subagent triển khai GUIDE và rà spec/security của planner, tôi review diff và chạy gate cuối. Skill Khoa đọc ở `F:/Fake_admin/Downloads/mobile/FE_Drone_Mobile/.agents/skills/khoa-roadguard-mobile/SKILL.md`, Mineral Flow 02 ngày 13/12, file không khai báo version, SHA-256 `f1f6f1dbb95deef2ab1c0dbf0b49ba8583462b832a3657f1fd7366b0db5d8ce6`.

## Chuyển BA và lane 07

INT-01–10 có ca offline. PM/SUP production onboarding chỉ hiện metadata unavailable. Khi có adapter/corpus đủ căn cứ, 07 ghép planner, semantic resolver, nguồn và Guide verifier, rồi chạy gate assembled theo [CR-03](03-intelligence-change-request.md). BA đối chiếu hai khóa unavailable với điều kiện fallback trong Prompt 03. [Ví dụ theo nguồn](../../intelligence/prompts/examples.md).
