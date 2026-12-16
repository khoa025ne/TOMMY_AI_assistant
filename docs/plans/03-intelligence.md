# Rules Skills và Onboarding Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Use superpowers:subagent-driven-development only when explicitly authorized. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Định nghĩa registry R01–R20/S01–S26 và GUIDE có evidence theo role.

**Architecture:** Lập kế hoạch deterministic sync từ context trusted. Persistence của tiến độ đi qua GuideProgressStore.

**Tech Stack:** Python 3.12, PyYAML, Pydantic, pytest.

**Spec:** `TOMMY_CODEX_PROMPT_PACK/03-RULES-SKILLS-WORKFLOWS.md` trong ZIP, [blueprint](../blueprint/product.md), [contracts](../blueprint/contracts.md).

## Global Constraints

- Python 3.12, Node 24 LTS, dependency lock chung. Tuân theo AGENTS và vùng ghi trong ownership.
- PM/SUP Web, hai mode `guide` và `assistant`; không ghi nghiệp vụ. Scope verified trước IO.
- Các phase local chỉ dùng fixture rõ nhãn. Không provider/BE/routing thật, Docker, push, deploy hoặc sửa repo chính.
- UTC trên wire, hiển thị `vi-VN` / `Asia/Ho_Chi_Minh`. Dữ liệu thiếu khác zero, source proposed không xác nhận live.
- Thực hiện trong worktree được cấp. Đọc source locator và kiểm baseline tag/branch/HEAD, không sửa setup/shared trong lane 01–06.

### Task 1 — Registry và prompt selection

**Files:** `src/tommy/intelligence/registry.py`, `intelligence/rules/index.yaml`, `intelligence/skills/index.yaml`, `intelligence/prompts/system.md`. Test `tests/intelligence/test_registry.py`.

**Interfaces consumed:** `SkillPlan(policy_version, intent_candidates, skill_ids, instructions, needs_retrieval, source_ids, allowed_tools, guide_course_id, exact_action, clarification)`.

**Produces:** Registry kiểm stable IDs, trigger/negative, role/approval và references.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **INT-01 · test_complete_registry.** Validate duplicate/missing/circular refs, owner, policy version/test ID, selective instructions, không nạp tất cả skills. Cố định assertion `assert len(rule_ids) == 20 and len(skill_ids) == 26`.
  - **INT-08 · test_proposed_registry.** PROPOSED giải thích riêng, không grant capability. Cố định assertion `assert not current_plan.allowed_tools and proposed_source.applicability == Applicability.PROPOSED`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/intelligence/test_registry.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/intelligence/test_registry.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope `uv run --locked --offline python scripts/check_scope.py 03-intelligence`, review delta của task, stage file cụ thể và commit local.

### Task 2 — Cấu trúc course và tiến độ

**Files:** `src/tommy/intelligence/guide.py`, `intelligence/workflows/pm.yaml`, `intelligence/workflows/sup.yaml`. Test `tests/intelligence/test_guide.py`.

**Interfaces consumed:** `GuidePort.select_step(context: VerifiedContext, progress: GuideProgress) -> GuideStep | None; apply_evidence(context: VerifiedContext, progress: GuideProgress, evidence: GuideEvidence) -> GuideProgress`.

**Produces:** CourseGuide chọn step từ evidence và version; role/source chưa xác minh trả unavailable.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **INT-04 · test_role_courses.** Dựng course theo source locator, chỉ active step đã verified, phần thiếu để unavailable. Cố định assertion `assert pm_step.source_ids and sup_step.source_ids`.
  - **INT-05 · test_click_not_completion.** Dùng event verified state/project hoặc DEMO riêng. Guard wrong role, condition, source, scope. Cố định assertion `assert after_click.completed == before_click.completed`.
  - **INT-06 · test_resume_version.** Resume actor/course/version; version mới revalidate bằng chứng. Cố định assertion `assert revised_course.completed == ()`.
  - **INT-07 · test_mobile_explainer.** OP/Crew/Reporter không cấp quyền Mobile hoặc suy vị trí từ upload. Cố định assertion `assert op_explanation_sources and not op_plan.allowed_tools`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/intelligence/test_guide.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/intelligence/test_guide.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope `uv run --locked --offline python scripts/check_scope.py 03-intelligence`, review delta của task, stage file cụ thể và commit local.

### Task 3 — Intent và giao tiếp

**Files:** `src/tommy/intelligence/planner.py`, `src/tommy/intelligence/samples.py`. Test `tests/intelligence/test_planner.py`.

**Interfaces consumed:** `IntelligencePort.plan(verified: VerifiedContext, message: str, mode: Mode) -> SkillPlan (sync)`.

**Produces:** PolicyPlanner và role prompt samples trả lời ngắn em–sếp.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **INT-02 · test_role_samples.** Prompt mẫu phân role/mode; lấy actor display_name. Cố định assertion `assert pm_samples != sup_samples`.
  - **INT-03 · test_scope_exact.** Exact match, accents/typo, không coi all commands đều chắc chắn. Cố định assertion `assert command.exact_action and not negated.exact_action`.
  - **INT-09 · test_unsafe_action_denied.** Tách giải thích thao tác và thực hiện, không write hay action ngoài registry. Cố định assertion `assert not approval_plan.exact_action`.
  - **INT-10 · test_clarify_missing.** Hỏi đúng entity thiếu, template missing/error và nguồn. Cố định assertion `assert ambiguous.clarification and not ambiguous.allowed_tools`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/intelligence/test_planner.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/intelligence/test_planner.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope `uv run --locked --offline python scripts/check_scope.py 03-intelligence`, review delta của task, stage file cụ thể và commit local.

## Review và bàn giao

- [ ] Chạy `uv run --locked --offline pytest tests/intelligence/test_registry.py tests/intelligence/test_guide.py tests/intelligence/test_planner.py -q`, lint và scope checker, lưu exit code và số test. Đối chiếu [coverage matrix](coverage.md) trước review.
- [ ] Kiểm source grounding, authorization trước side effects, typed failure, provenance và offline isolation. Handoff `docs/handoffs/03-intelligence.md` ghi constructor/import, files, known gaps, CR, commit SHA và cách tái chạy.

### Checklist triển khai trên baseline đã khóa

- [x] `PolicyRegistry.load(workspace)` trước composition. Kiểm schema, danh mục 20/26, DAG, source manifest, allowlist và hash policy bằng `test_registry.py`. Chặn YAML trùng khóa và prompt vượt trần byte.
- [x] `CourseGuide` qua `GuidePort`. Kiểm course PM/SUP unavailable, fixture có predicate đáng tin, next/resume/scope/provenance và version với `test_guide.py`. 07 ghép persistence qua `GuideProgressStore` khi có adapter.
- [x] `PolicyPlanner.plan(...)` qua `IntelligencePort`, `samples_for(...)` và template từ DTO đã xác minh. Kiểm exact/negation, project override, role, chọn tối thiểu, Mobile, nguồn PROPOSED, dữ liệu thiếu và output bằng `test_planner.py`.
- [x] Review theo file độc lập, sửa phát hiện và chạy fresh lane/full Python, Ruff, mypy, schema và ownership. Chứng cứ trong [handoff](../handoffs/03-intelligence.md).
- [ ] Commit local theo danh sách file đã review. Stage exit 128 do sandbox từ chối tạo `index.lock` ở Git metadata của worktree.
