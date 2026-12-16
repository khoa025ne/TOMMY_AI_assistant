import assert from "node:assert/strict";
import { test } from "node:test";

const loadLab = () => import("../src/features/lab/diagnostics.ts");
const localPreview = { kind: "local-preview", enabled: true, isDevelopment: true, hostname: "127.0.0.1" };
const serverView = (getLabView, reports) => getLabView({ kind: "server", developer: true, reports });
const event = {
  trace_id: "trace-01", timestamp: "2026-12-15T18:00:00Z", kind: "retrieval", duration_ms: 0, status: "ok",
};

test("lab_privilege defaults to forbidden and does not inherit PM or SUP access", async () => {
  const { getLabView } = await loadLab();
  const labView = getLabView();
  assert.equal(labView.status, 'forbidden');
  for (const role of ["PM", "SUP"]) {
    const reports = { get usage() { assert.fail("forbidden access read a report"); } };
    assert.equal(getLabView({ kind: "server", developer: false, role, reports }).status, "forbidden");
  }
  assert.equal(getLabView({ kind: "server", developer: "true" }).status, "forbidden");
  assert.equal(serverView(getLabView).status, "server");
});

test("local preview requires explicit dev config and loopback and has isolated fixture data", async () => {
  const { getLabView } = await loadLab();
  assert.equal(getLabView({ ...localPreview, enabled: false }).status, "forbidden");
  assert.equal(getLabView({ ...localPreview, isDevelopment: false }).status, "forbidden");
  assert.equal(getLabView({ ...localPreview, hostname: "localhost.example.test" }).status, "forbidden");
  assert.equal(getLabView(localPreview).status, "preview");
  assert.equal(getLabView({ ...localPreview, hostname: "[::1]" }).status, "preview");
  assert.equal(getLabView(localPreview).diagnostics.evaluation.type, "offline_contract");
  assert.equal(serverView(getLabView).diagnostics.evaluation, null);
  assert.equal(serverView(getLabView).diagnostics.usage, null);
});

test("usage preserves supplied zero, missing tokens and separately reported and estimated money", async () => {
  const { getLabView } = await loadLab();
  const report = {
    from_time: "2026-12-16T00:00:00Z", to_time: "2026-12-16T01:00:00Z",
    usage: { model_attempts: 2, model_successes: 0, output_tokens: 0, reported_vnd: null, estimated_vnd: "12.5" },
  };
  const { usage } = serverView(getLabView, { usage: report }).diagnostics;
  assert.equal(usage.modelAttempts, 2);
  assert.equal(usage.modelSuccesses, 0);
  assert.equal(usage.inputTokens, null);
  assert.equal(usage.outputTokens, 0);
  assert.equal(usage.retrievalCalls, null);
  assert.equal(usage.reportedVnd, null);
  assert.equal(usage.estimatedVnd, "12.5");
  assert.equal(serverView(getLabView, { usage: { ...report, usage: { model_attempts: 4 } } }).diagnostics.usage, null);
});

test("trace projection keeps stages and filters by local date and exact turn without exposing raw telemetry", async () => {
  const { getLabView, filterTraces } = await loadLab();
  const turns = [
    { turnId: "turn-01", report: { trace_id: event.trace_id, events: [{ ...event, metadata: { reason_code: "internal-code" } }] } },
    { turnId: "turn-02", report: { trace_id: event.trace_id, events: [{ ...event, kind: "context", timestamp: "2026-12-15T16:59:59Z" }] } },
  ];
  const { traces } = serverView(getLabView, { traces: turns }).diagnostics;
  assert.deepEqual(filterTraces(traces, { fromDate: "2026-12-16", toDate: "2026-12-16", turnId: "" }), [
    { turnId: "turn-01", stages: [{ kind: "retrieval", durationMs: 0, status: "ok" }] },
  ]);
  assert.deepEqual(filterTraces(traces, { fromDate: "", toDate: "", turnId: "turn-02" }), [
    { turnId: "turn-02", stages: [{ kind: "context", durationMs: 0, status: "ok" }] },
  ]);
  assert.doesNotMatch(JSON.stringify(traces), /internal-code|trace-01|metadata/);
  const invalid = { turnId: "turn-03", report: { trace_id: event.trace_id, events: [{ ...event, prompt: "raw prompt" }] } };
  assert.equal(serverView(getLabView, { traces: [invalid] }).diagnostics.traces, null);
});

test("model and registry only project supplied safe fields with exact known disabled reason", async () => {
  const { getLabView } = await loadLab();
  const { disabledReason, model, registry } = serverView(getLabView, {
    disabledReason: "unconfigured",
    model: { maskedCandidate: "••••-demo", estimatedRequestVnd: "0", key: "raw-model-key" },
    registry: { ruleCount: 0, skillCount: 1, activeRuleIds: [], activeSkillIds: ["offline_counts"], prompt: "raw prompt" },
  }).diagnostics;
  assert.deepEqual(model, { maskedCandidate: "••••-demo", estimatedRequestVnd: "0", disabledReason: null });
  assert.deepEqual(registry, { ruleCount: 0, skillCount: 1, activeRuleIds: [], activeSkillIds: ["offline_counts"] });
  assert.equal(disabledReason, "Tommy chưa cấu hình chức năng này.");
  const unsafe = serverView(getLabView, { model: { maskedCandidate: "sk-unmasked", estimatedRequestVnd: "raw payload" } }).diagnostics.model;
  assert.equal(unsafe.maskedCandidate, null);
  assert.equal(unsafe.estimatedRequestVnd, null);
});

test("knowledge and actual evaluations use the canonical report validation", async () => {
  const { getLabView } = await loadLab();
  const knowledge = { status: "ready", approved_sources: 0, indexed_chunks: 0, generation: "index-v1", as_of: event.timestamp };
  const evaluation = {
    report_id: "eval-01", executed_at: event.timestamp, passed: 0, failed: 0, blocked: 0, not_run: 1, evaluation_type: "live_integration",
  };
  const view = serverView(getLabView, { knowledge, evaluation });
  assert.equal(view.diagnostics.knowledge.generation, "index-v1");
  assert.equal(view.diagnostics.knowledge.approvedSources, 0);
  assert.equal(view.diagnostics.evaluation.type, "live_integration");
  assert.equal(view.diagnostics.evaluation.notRun, 1);
  assert.equal(serverView(getLabView, { evaluation: { ...evaluation, reasoning: "raw" } }).diagnostics.evaluation, null);
});
