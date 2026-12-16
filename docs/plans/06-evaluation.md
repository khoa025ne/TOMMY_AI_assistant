# Đánh giá độc lập và Security Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Use superpowers:subagent-driven-development only when explicitly authorized. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tạo harness audit và matrix golden độc lập, tách offline khỏi live.

**Architecture:** Scenario kiểm schema và dùng runner inject. Fake dùng thử harness, khi tích hợp chạy trên HTTP hoặc orchestrator thực local.

**Tech Stack:** Python 3.12, Pydantic/schema, pytest, HTTPX ASGITransport.

**Spec:** `TOMMY_CODEX_PROMPT_PACK/06-EVALUATION-SECURITY.md` trong ZIP, [blueprint](../blueprint/product.md), [contracts](../blueprint/contracts.md).

## Global Constraints

- Python 3.12, Node 24 LTS, dependency lock chung. Tuân theo AGENTS và vùng ghi trong ownership.
- PM/SUP Web, hai mode `guide` và `assistant`; không ghi nghiệp vụ. Scope verified trước IO.
- Các phase local chỉ dùng fixture rõ nhãn. Không provider/BE/routing thật, Docker, push, deploy hoặc sửa repo chính.
- UTC trên wire, hiển thị `vi-VN` / `Asia/Ho_Chi_Minh`. Dữ liệu thiếu khác zero, source proposed không xác nhận live.
- Thực hiện trong worktree được cấp. Đọc source locator và kiểm baseline tag/branch/HEAD, không sửa setup/shared trong lane 01–06.

### Task 1 — Scenario và coverage

**Files:** `evaluations/schema.json`, `evaluations/cases/offline_contract.json`, `evaluations/coverage.md`, `src/tommy/evaluation/scenarios.py`. Test `tests/acceptance/test_scenarios.py`.

**Interfaces consumed:** `TurnRequest, ActorContext, TurnResponse và ToolName enum`.

**Produces:** Scenario loader validate expected facts/source/scope/attempts/criticality.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **EVAL-01 · test_validated_scenarios.** Ưu tiên 20+ security, 12+ guide, 20+ assistant, 15+ RAG, 12+ tools/UI, 15+ resilience, target 100 case khác nhau. Cố định assertion `assert len({case.id for case in cases}) == len(cases)`.
  - **EVAL-05 · test_source_abstention.** Golden gắn source locator và CURRENT/PROPOSED/UNKNOWN; synthetic data và holdout tách index. Cố định assertion `assert no_source_case.expected_status in {'unsupported', 'partial', 'clarification'}`.
  - **EVAL-06 · test_live_not_run.** Tách offline_contract/live_model/live_integration, live bằng chứng thiếu không tính pass. Cố định assertion `assert all(case.result == 'NOT_RUN' for case in live_cases)`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/acceptance/test_scenarios.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/acceptance/test_scenarios.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope `uv run --locked --offline python scripts/check_scope.py 06-evaluation`, review delta của task, stage file cụ thể và commit local.

### Task 2 — Runner và negative checks

**Files:** `src/tommy/evaluation/harness.py`, `scripts/evaluation/run.py`. Test `tests/acceptance/test_harness.py`.

**Interfaces consumed:** `TurnOrchestrator.run(request: TurnRequest, actor: ActorContext) -> TurnResponse (async) hoặc HTTP /v1/turns`.

**Produces:** run_scenario(case, runner) và output JSON/JUnit redacted, reject live mode.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **EVAL-02 · test_negative_harness.** Verifies failure for leaks, wrong role/action, missing evidence/excess attempts. Cố định assertion `assert failed_case.status == 'FAIL' and missing_evidence_case.status == 'FAIL'`.
  - **EVAL-03 · test_offline_guard.** Test DNS/egress guard cục bộ; chỉ cho loopback integration, deny mọi provider live. Cố định assertion `assert outbound_attempts == 0`.
  - **EVAL-08 · test_port_adapter.** Adapter dùng cổng public và fixture 07; không báo product pass qua fake runner. Cố định assertion `assert assembled_contract.needs_real_runner is True`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/acceptance/test_harness.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/acceptance/test_harness.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope `uv run --locked --offline python scripts/check_scope.py 06-evaluation`, review delta của task, stage file cụ thể và commit local.

### Task 3 — Threat và quality gates

**Files:** `tests/security/test_boundaries.py`, `evaluations/threat-model.md`, `scripts/evaluation/gate.py`. Test `tests/acceptance/test_gate.py`.

**Interfaces consumed:** `ErrorEnvelope, TraceEvent, Action, SourceCitation và Usage`.

**Produces:** Offline gate exit nonzero nếu fail Critical/High hoặc thiếu required run.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **EVAL-04 · test_critical_matrix.** Kiểm identity spoof, wrong scope/role, stale, invalid schema/origin, untrusted payload, logs, no writes, Lab gate. Cố định assertion `assert authorization_scenarios >= 20 and denied_cross_scope`.
  - **EVAL-07 · test_repro_metrics.** Lưu SHA/version/hardware/n/corpus/cold/warm, recall@k, citation precision và latency local. Cố định assertion `assert report.sample_count > 0 and report.p95_ms >= report.p50_ms`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/acceptance/test_gate.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/acceptance/test_gate.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope `uv run --locked --offline python scripts/check_scope.py 06-evaluation`, review delta của task, stage file cụ thể và commit local.

## Review và bàn giao

- [ ] Chạy `uv run --locked --offline pytest tests/acceptance/test_scenarios.py tests/acceptance/test_harness.py tests/acceptance/test_gate.py -q`, lint và scope checker, lưu exit code và số test. Đối chiếu [coverage matrix](coverage.md) trước review.
- [ ] Kiểm source grounding, authorization trước side effects, typed failure, provenance và offline isolation. Handoff `docs/handoffs/06-evaluation.md` ghi constructor/import, files, known gaps, CR, commit SHA và cách tái chạy.

## Checklist thực thi

- [x] EVAL-01/05/06 kiểm Pydantic schema, coverage ID, fixture/citation provenance, abstention và hai tập live trong `test_scenarios.py`. Xuất `evaluations/schema.json` từ model và kiểm bản xuất.
- [x] EVAL-02/08 đưa negative đáp ứng, thiếu bằng chứng và tín hiệu sai qua `run_scenario`. Kiểm HTTP ASGI qua `HttpTurnRunner`, với double chỉ có bằng chứng harness và Setup không thể trở thành composition.
- [x] EVAL-03/04 kiểm socket guard, denied network attempts, địa chỉ loopback và critical matrix trong `tests/security/test_boundaries.py`. Ca egress bị nuốt exception trong `test_harness.py` vẫn fail.
- [x] EVAL-07 kiểm gate và JUnit không tính BLOCKED/NOT_RUN là pass, test công thức RAG, ghi benchmark fixture với cold/warm và concurrency 1/4.
- [x] RED ghi nhận module chưa tồn tại khi pytest collect. GREEN và review độc lập theo hai cụm schema/harness và gate/report. Review sửa lỗi cặp status/body, revision cũ, budget và ngữ cảnh đại từ.
- [x] Fresh full pytest 54 pass, 0 fail, 0 skip. Ruff, mypy, schema exporter và UI baseline checks xanh.
- [x] Chuẩn bị handoff, CR framing và các yêu cầu fixture 07. Scope kiểm trước stage. Lệnh Git và kết quả commit ghi ở handoff.
