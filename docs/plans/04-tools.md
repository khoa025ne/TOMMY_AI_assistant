# Tools Điều hướng và GIS Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Use superpowers:subagent-driven-development only when explicitly authorized. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Cung cấp bridge read-only, scoped và capability-gated cho semantic intents.

**Architecture:** Inventory tĩnh với source locator trước mapping. Mock transport và tagged fixtures test theo port; mapping live mặc định unavailable.

**Tech Stack:** Python 3.12, HTTPX MockTransport, Pydantic, pytest.

**Spec:** `TOMMY_CODEX_PROMPT_PACK/04-TOOLS-INTEGRATIONS.md` trong ZIP, [blueprint](../blueprint/product.md), [contracts](../blueprint/contracts.md).

## Global Constraints

- Python 3.12, Node 24 LTS, dependency lock chung. Tuân theo AGENTS và vùng ghi trong ownership.
- PM/SUP Web, hai mode `guide` và `assistant`; không ghi nghiệp vụ. Scope verified trước IO.
- Các phase local chỉ dùng fixture rõ nhãn. Không provider/BE/routing thật, Docker, push, deploy hoặc sửa repo chính.
- UTC trên wire, hiển thị `vi-VN` / `Asia/Ho_Chi_Minh`. Dữ liệu thiếu khác zero, source proposed không xác nhận live.
- Thực hiện trong worktree được cấp. Đọc source locator và kiểm baseline tag/branch/HEAD, không sửa setup/shared trong lane 01–06.

### Task 1 — Catalog capability

**Files:** `integrations/roadguard/capabilities.yaml`, `src/tommy/tools/capabilities.py`. Test `tests/tools/test_capabilities.py`.

**Interfaces consumed:** `CapabilityPort.get(capability_id: CapabilityId | ToolName, actor: ActorContext | None) -> Capability`.

**Produces:** SourceCapabilities với reason cho mỗi gate.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **TOOL-01 · test_source_mapping.** Inventory per op method/path/schema/security/role/precondition từ manifest; nêu status source-only. Cố định assertion `assert known.source_locator and known.source_version`.
  - **TOOL-02 · test_disabled_proposed.** Chặn PROPOSED/UNKNOWN và thiếu identity/exchange, quy tắc không probing. Cố định assertion `assert proposed.available is False`.
  - **TOOL-12 · test_handoff_gaps.** Ghi BE handoff API reuse, missing DTO/provenance/phân quyền dự án. Không đoán endpoint. Cố định assertion `assert {'auth_exchange', 'deployment_contract'} <= set(gaps)`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/tools/test_capabilities.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/tools/test_capabilities.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope `uv run --locked --offline python scripts/check_scope.py 04-tools`, review delta của task, stage file cụ thể và commit local.

### Task 2 — Executor và typed projection

**Files:** `src/tommy/tools/executor.py`, `src/tommy/tools/projections.py`. Test `tests/tools/test_executor.py`.

**Interfaces consumed:** `ToolPort.execute(call: ToolCall, context: VerifiedContext, budget: RequestBudget) -> ToolResult; RoadGuardPort.read(operation: RoadGuardRead, context: VerifiedContext) -> ToolResult (async)`.

**Produces:** ScopedToolExecutor và MockRoadGuardRead; project actor và revision kiểm trước IO.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **TOOL-03 · test_authorize_before_read.** Test unauthorized project/role/revision, same scope cả output. Cố định assertion `assert denied.status == OperationStatus.FORBIDDEN and mock_requests == 0`.
  - **TOOL-04 · test_mock_reads_only.** Mock transport explicit, 429/timeout/pagination, no fallback live. Cố định assertion `assert outbound_attempts == 0 and result.provenance == Provenance.DEMO`.
  - **TOOL-05 · test_validated_calls.** Only frozen discriminated union và strict args; không URL/write. Cố định assertion `assert unknown_call_was_rejected and mock_requests == 0`.
  - **TOOL-06 · test_typed_evidence.** Stable evidence IDs, timestamp, shape an toàn. Cố định assertion `assert result.evidence_ids and result.scope == verified.scope`.
  - **TOOL-07 · test_incomplete_page.** Cursor/coverage thiếu vs empty, stale/unknown flags. Cố định assertion `assert incomplete.status == OperationStatus.PARTIAL and reported_count is None`.
  - **TOOL-08 · test_deterministic_facts.** Tính từ input complete, có denominator/unit, không giả timeline. Cố định assertion `assert closed_count == expected_closed_fixture_rows`.
  - **TOOL-09 · test_op_upload.** Upload/clips/coverage tách OP về hiện trường. Cố định assertion `assert op_return_fact is None`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/tools/test_executor.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/tools/test_executor.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope `uv run --locked --offline python scripts/check_scope.py 04-tools`, review delta của task, stage file cụ thể và commit local.

### Task 3 — Navigation routing và handoff

**Files:** `src/tommy/tools/navigation.py`, `src/tommy/tools/routing.py`, `integrations/routing/capabilities.yaml`. Test `tests/tools/test_actions_routing.py`.

**Interfaces consumed:** `NavigationPort.validate(action: Action, context: VerifiedContext) -> ActionDecision; RoutingPort.route(query: RoutingQuery, context: VerifiedContext) -> RoutingResult (async)`.

**Produces:** ActionRegistry theo source/revision/role; DisabledRouting và synthetic-only fixture.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **TOOL-10 · test_action_revision.** Kiểm data semantic, roles, project/entity; prefill draft, copy plain text. Cố định assertion `assert stale.allowed is False and valid.action.scope == verified.scope`.
  - **TOOL-11 · test_routing_handoff.** Origin/dest/mode/preference/range, tách shortest/fastest và evidence; copy chỉ dữ kiện đã có. Cố định assertion `assert unconfigured.distance_m is None and unconfigured.status == OperationStatus.UNAVAILABLE`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/tools/test_actions_routing.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/tools/test_actions_routing.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope `uv run --locked --offline python scripts/check_scope.py 04-tools`, review delta của task, stage file cụ thể và commit local.

## Review và bàn giao

- [ ] Chạy `uv run --locked --offline pytest tests/tools/test_capabilities.py tests/tools/test_executor.py tests/tools/test_actions_routing.py -q`, lint và scope checker, lưu exit code và số test. Đối chiếu [coverage matrix](coverage.md) trước review.
- [ ] Kiểm source grounding, authorization trước side effects, typed failure, provenance và offline isolation. Handoff `docs/handoffs/04-tools.md` ghi constructor/import, files, known gaps, CR, commit SHA và cách tái chạy.

## Checklist thực thi tại baseline 21b40ea8

- [x] Catalog `SourceCapabilities.get` và inventory YAML bao phủ registry. Phân biệt source snapshot, đề xuất, lỗ hổng và fixture opt-in. Kiểm TOOL-01/02/12 và đối chiếu locator từ audit độc lập.
- [x] `ScopedToolExecutor.execute` theo một turn, kiểm revision, actor, role, entity, capability và budget. `MockRoadGuardRead.read` chỉ nhận MockTransport, kiểm từng record và chiếu qua `projections.py`. Kiểm TOOL-03..09, lỗi upstream, replay song song và cancel.
- [x] `ActionRegistry.validate/resolve` đối chiếu action do server cấp, tái kiểm khi click. `DisabledRouting.route` và `FixtureRouting.route` chỉ chiếu kết quả đã cấp quyền. Kiểm TOOL-10/11, draft, handoff và report cùng scope.
- [x] Review spec, security, source, owner boundary. Gate fresh toàn bộ Python, schema và scope đã chạy. Kết quả Git và giới hạn ghi ở handoff.
