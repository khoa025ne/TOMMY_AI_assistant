import type { ValidateFunction } from "ajv";
import Ajv2020 from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import openApi from "../../../../contracts/http.openapi.json" with { type: "json" };
import previewReports from "./preview.json" with { type: "json" };

export interface LabReports {
  usage?: unknown;
  knowledge?: unknown;
  traces?: unknown;
  evaluation?: unknown;
  model?: unknown;
  registry?: unknown;
  disabledReason?: unknown;
}

export type LabAccess =
  | { kind: "server"; developer: boolean; reports?: LabReports }
  | { kind: "local-preview"; enabled: boolean; isDevelopment: boolean; hostname: string };

type LabView = { status: "forbidden" } | { status: "server" | "preview"; diagnostics: LabDiagnostics };

type KnowledgeStatus = "ready" | "unavailable" | "stale";
type EvaluationType = "offline_contract" | "live_model" | "live_integration";
type TraceKind = "context" | "router" | "retrieval" | "model" | "tool" | "validator" | "budget" | "turn";
type TraceStatus = "ok" | "partial" | "denied" | "unavailable" | "error" | "cancelled";

interface UsageReport {
  from_time: string;
  to_time: string;
  usage: {
    model_attempts?: number;
    model_successes?: number;
    model_failures?: number;
    input_tokens?: number | null;
    output_tokens?: number | null;
    retrieval_calls?: number;
    reported_vnd?: string | null;
    estimated_vnd?: string | null;
    pricing_version?: string | null;
  };
}

interface KnowledgeReport {
  status: KnowledgeStatus;
  generation?: string | null;
  approved_sources: number;
  indexed_chunks: number;
  as_of: string;
}

interface EvaluationReport {
  evaluation_type: EvaluationType;
  executed_at: string;
  passed: number;
  failed: number;
  blocked: number;
  not_run: number;
}

interface TraceReport {
  trace_id: string;
  events: Array<{
    trace_id: string;
    timestamp: string;
    kind: TraceKind;
    duration_ms: number;
    status: TraceStatus;
  }>;
}

interface TraceStage {
  kind: TraceKind;
  durationMs: number;
  status: TraceStatus;
}

interface LabTrace {
  turnId: string;
  events: Array<{ timestamp: string; stage: TraceStage }>;
}

export interface TraceFilter {
  fromDate: string;
  toDate: string;
  turnId: string;
}

export interface LabDiagnostics {
  disabledReason: string | null;
  model: ReturnType<typeof projectModel>;
  registry: ReturnType<typeof projectRegistry>;
  usage: ReturnType<typeof projectUsage>;
  knowledge: ReturnType<typeof projectKnowledge>;
  evaluation: ReturnType<typeof projectEvaluation>;
  traces: LabTrace[] | null;
}

const { EvalReport, KnowledgeStatus, TraceReport, TraceEvent, TraceEventKind, TraceMetadata, Usage, UsageReport } =
  openApi.components.schemas;
const schemaId = "https://schemas.tommy.local/lab-reports";
const ajv = new Ajv2020({ strictSchema: false, strictTypes: false });
addFormats(ajv);
// The OpenAPI component refs are relative to the containing document.
ajv.addSchema({
  components: { schemas: { EvalReport, KnowledgeStatus, TraceReport, TraceEvent, TraceEventKind, TraceMetadata, Usage, UsageReport } },
}, schemaId);
const validateUsage = getValidator<UsageReport>("UsageReport");
const validateKnowledge = getValidator<KnowledgeReport>("KnowledgeStatus");
const validateEvaluation = getValidator<EvaluationReport>("EvalReport");
const validateTrace = getValidator<TraceReport>("TraceReport");

const loopbackHosts = new Set(["localhost", "127.0.0.1", "[::1]", "::1"]);
const dateInVietnam = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Ho_Chi_Minh" });
const safeIdentifier = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/;
const safeMaskedModel = /^••••(?:-[A-Za-z0-9]{1,8})?$/;
const vndNumber = /^-?\d{1,16}(?:\.\d{1,16})?(?:[Ee][+-]?\d{1,3})?$/;
const disabledReasons = new Map([
  ["unconfigured", "Tommy chưa cấu hình chức năng này."],
  ["unauthenticated", "Tommy chưa xác thực được phiên."],
  ["forbidden", "Phiên này không có quyền Developer Lab."],
  ["upstream_unavailable", "Nguồn báo cáo hiện không khả dụng."],
  ["timeout", "Yêu cầu báo cáo đã hết thời gian chờ."],
]);

function getValidator<T>(name: string): ValidateFunction<T> {
  const validate = ajv.getSchema<T>(`${schemaId}#/components/schemas/${name}`);
  if (!validate || "$async" in validate) throw new Error(`Missing synchronous Lab schema ${name}`);
  return validate;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function disabledReason(value: unknown): string | null {
  return typeof value === "string" ? disabledReasons.get(value) ?? null : null;
}

function vnd(value: unknown): string | null {
  if (typeof value !== "string" || !vndNumber.test(value)) return null;
  const numericValue = Number(value);
  return Number.isFinite(numericValue) && numericValue >= 0 ? value : null;
}

function count(value: unknown): number | null {
  return typeof value === "number" && Number.isInteger(value) && value >= 0 && value <= 1e12 ? value : null;
}

function ids(value: unknown): string[] | null {
  if (!Array.isArray(value) || value.length > 100) return null;
  if (!value.every((id) => typeof id === "string" && safeIdentifier.test(id))) return null;
  return [...new Set(value)];
}

function isDateTime(value: string): boolean {
  return Number.isFinite(Date.parse(value));
}

function projectModel(value: unknown) {
  if (!isRecord(value)) return null;
  const candidate = value.maskedCandidate;
  return {
    maskedCandidate: typeof candidate === "string" && safeMaskedModel.test(candidate) ? candidate : null,
    estimatedRequestVnd: vnd(value.estimatedRequestVnd),
    disabledReason: disabledReason(value.disabledReason),
  };
}

function projectRegistry(value: unknown) {
  if (!isRecord(value)) return null;
  return {
    ruleCount: count(value.ruleCount),
    skillCount: count(value.skillCount),
    activeRuleIds: ids(value.activeRuleIds),
    activeSkillIds: ids(value.activeSkillIds),
  };
}

function projectUsage(value: unknown) {
  if (!validateUsage(value) || !isDateTime(value.from_time) || !isDateTime(value.to_time)) return null;
  if (Date.parse(value.from_time) > Date.parse(value.to_time)) return null;
  const { usage } = value;
  if (usage.model_attempts !== undefined && (usage.model_successes ?? 0) + (usage.model_failures ?? 0) > usage.model_attempts) {
    return null;
  }
  return {
    fromTime: value.from_time,
    toTime: value.to_time,
    modelAttempts: usage.model_attempts ?? null,
    modelSuccesses: usage.model_successes ?? null,
    inputTokens: usage.input_tokens ?? null,
    outputTokens: usage.output_tokens ?? null,
    retrievalCalls: usage.retrieval_calls ?? null,
    reportedVnd: vnd(usage.reported_vnd),
    estimatedVnd: vnd(usage.estimated_vnd),
    pricingVersion: usage.pricing_version ?? null,
  };
}

function projectKnowledge(value: unknown) {
  if (!validateKnowledge(value) || !isDateTime(value.as_of)) return null;
  return {
    status: value.status,
    generation: value.generation ?? null,
    approvedSources: value.approved_sources,
    indexedChunks: value.indexed_chunks,
    asOf: value.as_of,
  };
}

function projectEvaluation(value: unknown) {
  if (!validateEvaluation(value) || !isDateTime(value.executed_at)) return null;
  return { type: value.evaluation_type, executedAt: value.executed_at, passed: value.passed, failed: value.failed, blocked: value.blocked, notRun: value.not_run };
}

function projectTraces(value: unknown): LabTrace[] | null {
  if (!Array.isArray(value) || value.length > 100) return null;
  const traces: LabTrace[] = [];
  for (const trace of value) {
    if (!isRecord(trace) || typeof trace.turnId !== "string" || !safeIdentifier.test(trace.turnId) || !validateTrace(trace.report)) {
      return null;
    }
    const { events, trace_id: traceId } = trace.report;
    if (!events.every((event) => event.trace_id === traceId && isDateTime(event.timestamp))) return null;
    traces.push({
      turnId: trace.turnId,
      events: events.map((event) => ({
        timestamp: event.timestamp,
        stage: { kind: event.kind, durationMs: event.duration_ms, status: event.status },
      })),
    });
  }
  return traces;
}

function projectReports(reports: LabReports = {}): LabDiagnostics {
  return {
    disabledReason: disabledReason(reports.disabledReason),
    model: projectModel(reports.model),
    registry: projectRegistry(reports.registry),
    usage: projectUsage(reports.usage),
    knowledge: projectKnowledge(reports.knowledge),
    evaluation: projectEvaluation(reports.evaluation),
    traces: projectTraces(reports.traces),
  };
}

export function getLabView(access?: LabAccess): LabView {
  if (access?.kind === "server" && access.developer === true) {
    return { status: "server", diagnostics: projectReports(access.reports) };
  }
  if (access?.kind === "local-preview" && access.enabled === true && access.isDevelopment === true && loopbackHosts.has(access.hostname)) {
    return { status: "preview", diagnostics: projectReports(previewReports) };
  }
  return { status: "forbidden" };
}

export function filterTraces(traces: LabTrace[], { fromDate, toDate, turnId }: TraceFilter) {
  const matches: Array<{ turnId: string; stages: TraceStage[] }> = [];
  for (const trace of traces) {
    if (turnId && trace.turnId !== turnId) continue;
    const events = trace.events.filter(({ timestamp }) => {
      const day = dateInVietnam.format(new Date(timestamp));
      return (!fromDate || day >= fromDate) && (!toDate || day <= toDate);
    });
    events.sort((first, second) => Date.parse(first.timestamp) - Date.parse(second.timestamp));
    if (events.length) matches.push({ turnId: trace.turnId, stages: events.map(({ stage }) => stage) });
  }
  return matches;
}
