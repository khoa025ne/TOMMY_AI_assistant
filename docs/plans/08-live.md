# Live Provider và RoadGuard tích hợp có phê duyệt Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Use superpowers:subagent-driven-development only when explicitly authorized. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Xác định các bước nghiệm thu live sau local candidate và cho phép mới.

**Architecture:** Kiểm docs và quyền trước. Live chỉ chạy trên staging/read-only đã được duyệt, có giới hạn host, tiền, dữ liệu và rollback.

**Tech Stack:** Cổng Tommy đã ghép, HTTPX, provider/BE contract được duyệt sau 07.

**Spec:** `TOMMY_CODEX_PROMPT_PACK/08-LIVE-INTEGRATION-DEFERRED.md` trong ZIP, [blueprint](../blueprint/product.md), [contracts](../blueprint/contracts.md).

## Global Constraints

- Python 3.12, Node 24 LTS, dependency lock chung. Tuân theo AGENTS và vùng ghi trong ownership.
- PM/SUP Web, hai mode `guide` và `assistant`; không ghi nghiệp vụ. Scope verified trước IO.
- Các phase local chỉ dùng fixture rõ nhãn. Không provider/BE/routing thật, Docker, push, deploy hoặc sửa repo chính.
- UTC trên wire, hiển thị `vi-VN` / `Asia/Ho_Chi_Minh`. Dữ liệu thiếu khác zero, source proposed không xác nhận live.
- Thực hiện trong worktree được cấp. Đọc source locator và kiểm baseline tag/branch/HEAD, không sửa setup/shared trong lane 01–06.

**Deferred.** Các bước live bên dưới phụ thuộc phê duyệt mới theo Prompt 08; mọi live test ở setup là NOT_RUN.

### Task 1 — Consent và dry gate

**Files:** `docs/handoffs/08-live.md`. Test `tests/security/test_live_opt_in.py`.

**Interfaces consumed:** `CapabilityPort.get(capability_id: CapabilityId | ToolName, actor: ActorContext | None) -> Capability`.

**Produces:** Gate live hoạt động sau explicit consent, source policy và budget.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **LIVE-GATE · test_opt_in.** Cần LOCAL_READY, provider docs/retention, Base URL, approve synthetic payload, max VND/attempts/host trước mức 5–20 có giới hạn. Cố định assertion `assert not capability.available and outbound_attempts == 0`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/security/test_live_opt_in.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/security/test_live_opt_in.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope đối chiếu phạm vi và nguồn phê duyệt, review delta của task, stage file cụ thể và commit local.

### Task 2 — Provider smoke và auth/read contract

**Files:** `docs/handoffs/08-live.md`. Test `tests/security/test_live_boundary.py`.

**Interfaces consumed:** `ModelPort.complete, RoadGuardPort.read, NavigationPort.validate, RoutingPort.route theo frozen protocols`.

**Produces:** Sau approval mới pin contract, staging read-only, policy data, CSRF/identity exchange, không FE change ngoài scope.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **LIVE-VERIFY · test_provider_quota.** Ưu tiên mock trước. Approved smoke ghi pricing, errors, JSON/tool/stream behavior, timeout/rate, Vietnamese grounded quality; unknown billing thì dừng. Cố định assertion `assert spend_vnd <= approved_budget_vnd and unauthorized_data_egress == 0`.
  - **LIVE-BOUNDARY · test_read_boundary.** So lại snapshot manifest, exact DTO/security/pagination, role/revoke/policy, provider và GIS. Web tích hợp cần phạm vi được duyệt riêng. Cố định assertion `assert mutation_attempts == 0 and live_actor.project_is_verified`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/security/test_live_boundary.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/security/test_live_boundary.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope đối chiếu phạm vi và nguồn phê duyệt, review delta của task, stage file cụ thể và commit local.

### Task 3 — Release và rollback

**Files:** `docs/handoffs/08-live.md`. Test `tests/acceptance/test_live_release_gate.py`.

**Interfaces consumed:** `GET /v1/capabilities và report live đánh dấu evidence theo version`.

**Produces:** Đánh giá LIVE_BLOCKED/LIVE_CANDIDATE cùng gate và rollback.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **LIVE-RELEASE · test_readiness.** So offline/live evidence, spend, privacy, latency. Deploy/push vẫn cần ủy quyền riêng. Cố định assertion `assert all(approved_gate_results) and report.live_checks_not_run == []`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/acceptance/test_live_release_gate.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/acceptance/test_live_release_gate.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope đối chiếu phạm vi và nguồn phê duyệt, review delta của task, stage file cụ thể và commit local.

## Review và bàn giao

- [ ] Chạy test đầy đủ theo gate của prompt, lưu exit code và số test. Đối chiếu [coverage matrix](coverage.md) trước review.
- [ ] Kiểm source grounding, authorization trước side effects, typed failure, provenance và offline isolation. Handoff `docs/handoffs/08-live.md` ghi constructor/import, files, known gaps, CR, commit SHA và cách tái chạy.
