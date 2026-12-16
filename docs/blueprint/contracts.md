# Hợp đồng Tommy 1.0.0

Nguồn Prompt 00 §C–D, các prompt lane 01–08. Canonical Python tại [contracts package](../../src/tommy/contracts), schema xuất bằng `scripts/export_contracts.py` và kiểm với `--check`. [OpenAPI local](../../contracts/http.openapi.json), [registry semantic](../../contracts/registry.json), [fixture](../../contracts/fixtures) là giao diện Tommy. Nguồn RoadGuard chỉ được mapping tại adapter sau kiểm chứng.

## Payload và cổng

- `TurnRequest(conversation_id, client_turn_id, mode, message, context?)`. Context gồm project_id, screen_id, entity_type/entity_id, filter và revision gợi ý. Identifiers dài ≤128, semantic IDs là enum. Scope verified gồm conversation_id, project_id và revision. ActorContext gồm actor_id, display_name, role, permitted_project_ids, session_id, demo và developer, dựng ở server.
- `TurnResponse(turn_id, status, message, scope, provenance, sources, facts, actions, guide, warnings, usage, trace_id, as_of, error?)`. Status ok/partial/clarification/unsupported/error/cancelled. Facts có fact_id, label, typed value, unit, state và evidence_id. Sources chứa source_id, version, locator, kind, timestamp, applicability. Null là unknown. Timestamps nhận offset/RFC3339 và normalize UTC; UI vi-VN, Asia/Ho_Chi_Minh. JSON Schema cho shape; các invariant liên field tiếp tục được thực thi ở Python/consumer.
- `Action` discriminated bằng type. NAVIGATE, OPEN_ENTITY, APPLY_FILTER, HIGHLIGHT_ELEMENT, FOCUS_MAP, SHOW_REPORT, PREFILL_FORM, COPY_CONTENT dùng data schema riêng. action_id, scope, provenance, expires_at và evidence_ids phải do server xác nhận. Không chuyển raw URL hoặc tool payload. GuideStep có step_id, title, instruction, condition/criterion, action và source IDs. GuideProgress có actor, course/version và evidence validated. Navigation không được tính là chứng cứ tiến độ.
- [ports.py](../../src/tommy/contracts/ports.py) chốt chữ ký. `ModelPort.complete(request, budget)`, `EmbeddingPort.embed(texts)`, `RetrievalPort.retrieve(query)`, `ToolPort.execute(call, context, budget)`, `RoadGuardPort.read(operation, context)`, `RoutingPort.route(query, context)` đều async. `IntelligencePort.plan(verified, message, mode)`, `GuidePort.select_step(context, progress)` và `apply_evidence(context, progress, evidence)`, `CapabilityPort.get(capability_id, actor)` và `NavigationPort.validate(action, context)` sync. RoadGuardRead chỉ có các operation đọc trong registry. Routing requires origin/destination/mode/preference; result mang distance/ETA/source/as_of hoặc unavailable.
- `ContextPort.verify(request, actor)` async giải quyết scope. `SessionStore.resolve/revoke`, `ConversationStore.list/get/claim/finalize/cancel`, `UsageStore.record/record_trace/read_trace`, `GuideProgressStore.get/save` mô tả lưu trữ, all async. Version/timestamps khi lưu không đưa prompt, chain-of-thought hoặc raw tool output vào trace. Writes dùng optimistic revision. `TurnOrchestrator.run(request, actor)` async, `stream(request, actor)` trả AsyncIterator cùng execution.

`ContextInput` yêu cầu có cả `entity_type` và `entity_id` nếu gửi một trong hai. `VerifiedContext.scope.project_id` phải nằm trong `actor.permitted_project_ids` nếu có. Response `VERIFIED` không thể trích dẫn nguồn `fixture`. Giá trị fact `missing` hoặc `unsupported` phải là `null`. Fact `known` phải có giá trị. Các kiểm tra này chạy khi dựng payload ở server.

## HTTP local

| Route | Thành công khi đã cấu hình | Quyền và hành vi |
|---|---|---|
| GET /healthz | 200 Health | Loopback, stage setup chỉ xác nhận service sống. |
| GET /v1/capabilities | 200 Capabilities | Chỉ thông tin public, không probe network, availability tách configured/verified. |
| POST /v1/demo/session | 201 DemoSessionResponse | Yêu cầu demo opt-in + peer/Host loopback + allowlisted Origin; preset pm/sup; trả token opaque 30 phút và DEMO. |
| POST /v1/turns | 200 TurnResponse | Bearer Tommy. Dedup theo actor/session/conversation/client_turn_id; giữ request fingerprint. New conversation_id được claim cho owner đầu tiên; ID đã có ngoài scope trả 404. |
| GET /v1/conversations | 200 ConversationPage | Bearer. Cursor opaque scoped, limit 1–100 mặc định 20; lọc scope trước pagination. |
| GET /v1/conversations/{id} | 200 ConversationDetail | Bearer. History theo owner, project revision; lỗi 404 cho tài nguyên ngoài scope. |
| POST /v1/turns/{id}/cancel | 200 CancelResult | Bearer. Đánh dấu cancelled atomically, đã final trả already_final; lặp lại idempotent. |
| POST /v1/turns/stream | 200 text/event-stream | Fetch POST, Bearer, cùng payload/dedup với turns. |
| GET /v1/lab/usage; /traces/{trace_id}; /knowledge; /evaluation | 200 UsageReport, TraceReport, KnowledgeStatus, EvalReport | Bearer và developer server-side; tất cả dưới /v1/lab. Trace owner scope. |

Status transport: 400 invalid request framing, 401 thiếu/expired auth, 403 role/origin/demo gate, 404 missing/non-owner, 409 conflict/in-flight hoặc stale revision, 413 payload lớn, 422 schema, 429 quota, 500 lỗi nội bộ, 503 unconfigured/unavailable và 504 timeout. 07 áp dụng theo stage; Setup hiện trả typed 503 cho endpoint nghiệp vụ đã có demo auth. Ví dụ body `{"error":{"code":"unconfigured","safe_message":"Tommy chưa cấu hình chức năng này.","retryable":false}}`. Không gửi stack, raw request, secret hoặc upstream path trong lỗi.

CORS chỉ 127.0.0.1:5178 và :8010 mặc định, GET/POST, Authorization/Content-Type, không credentials. Peer và host phải là 127.0.0.1, không tin forwarded headers. Session token giữ ở bộ nhớ browser, không gửi sang RoadGuard. Response không cache.

## Replay, cancellation và stream

Retry cùng ID và payload trả kết quả đã có; lượt đang chạy trả 409, payload khác trả 409, ID ngoài scope trả 404. Có thể retry transport cùng ID; muốn lượt mới phải dùng ID mới sau khi xác nhận scope. Scope đổi làm tăng revision, chặn action/evidence và final tới muộn. Hủy người dùng idempotent; không reset budget, không ghi đè kết quả final.

SSE `event: start|progress|final|error|done` với `data:` JSON matching StreamEvent. Start cấp turn_id, progress chỉ là stage public, sau đó đúng một final hoặc error rồi done. Before-start errors là HTTP ErrorEnvelope. Client validate final trước render, tránh double submit khi reconnect, gửi cancel tường minh và bỏ kết quả cũ sau khi đổi scope. Offline fixture cần dán nhãn DEMO.
