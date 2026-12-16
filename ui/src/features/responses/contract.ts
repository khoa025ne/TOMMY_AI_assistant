import Ajv2020 from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';
import openapi from '../../../../contracts/http.openapi.json' with { type: 'json' };
import actionSchema from '../../../../contracts/schemas/Action.json' with { type: 'json' };
import progressSchema from '../../../../contracts/schemas/GuideProgress.json' with { type: 'json' };
import streamSchema from '../../../../contracts/schemas/StreamEvent.json' with { type: 'json' };
import registry from '../../../../contracts/registry.json' with { type: 'json' };

export type Mode = 'guide' | 'assistant';
export type Role = 'PM' | 'SUP';
export type Provenance = 'DEMO' | 'VERIFIED';
export type Applicability = 'CURRENT' | 'PROPOSED' | 'UNKNOWN';
export type ScreenId = keyof typeof screenLabels;
export type EntityRef = { entity_type: 'project' | 'incident' | 'defect' | 'survey' | 'repair_package' | 'field_task'; entity_id: string };
export type ContextInput = Partial<EntityRef> & { project_id?: string | null; screen_id?: ScreenId | null; revision?: number | null; filter?: Filter | null };
type Filter = { status_code?: string | null; assigned_to_me?: boolean | null };
export type Scope = { conversation_id: string; project_id?: string | null; revision: number };
export type Actor = { actor_id: string; display_name: string; role: Role; permitted_project_ids: string[]; session_id: string; demo: boolean; developer?: boolean };
export type SafeError = { code: string; safe_message: string; retryable: boolean };
export type TurnRequest = { conversation_id: string; client_turn_id: string; mode: Mode; message: string; context?: ContextInput | null };
export type Source = { source_id: string; version: string; locator: string; kind: 'document' | 'api' | 'routing' | 'fixture'; timestamp: string; applicability: Applicability };
export type Fact = { fact_id: string; label: string; value: string | number | boolean | null; unit: 'count' | 'm' | 'km' | 's' | 'min' | 'percent' | 'ratio' | 'status' | 'text' | 'bool'; state: 'known' | 'partial' | 'stale' | 'missing' | 'unsupported'; evidence_id: string };

type ActionData = {
  NAVIGATE: { screen_id: ScreenId };
  OPEN_ENTITY: { screen_id: ScreenId; entity: EntityRef };
  APPLY_FILTER: { screen_id: ScreenId; filter: Filter };
  HIGHLIGHT_ELEMENT: { screen_id: ScreenId; element_id: string };
  FOCUS_MAP: { screen_id: 'map'; center: { latitude: number; longitude: number } };
  SHOW_REPORT: { report_id: string };
  PREFILL_FORM: { screen_id: ScreenId; draft_title: string; draft_notes: string; draft_only: true };
  COPY_CONTENT: { content: string };
};
export type Action = { [T in keyof ActionData]: { type: T; data: ActionData[T] } }[keyof ActionData] & {
  action_id: string; label: string; scope: Scope; provenance: Provenance; expires_at: string; evidence_ids: string[];
};
type EvidenceKind = 'project_event' | 'verified_state' | 'demo_event';
type GuideCondition = { kind: EvidenceKind; predicate_id: string; description: string };
type GuideEvidence = { evidence_id: string; step_id: string; kind: EvidenceKind; scope: Scope; observed_at: string; source_ids: string[] };
export type GuideStep = { step_id: string; title: string; instruction: string; precondition?: GuideCondition | null; completion_criterion: GuideCondition; target_action?: Action | null; source_ids: string[] };
export type GuideView = { course_id: string; version: string; step?: GuideStep | null; progress_revision: number; completed_step_ids?: string[] };
export type TurnResponse = {
  turn_id: string; status: 'ok' | 'partial' | 'clarification' | 'unsupported' | 'error' | 'cancelled'; message: string;
  scope: Scope; provenance: Provenance; sources?: Source[]; facts?: Fact[]; actions?: Action[]; guide?: GuideView | null;
  warnings?: string[]; usage: Record<string, unknown>; trace_id: string; as_of: string; error?: SafeError | null;
};
export type Stage = 'context' | 'retrieval' | 'model' | 'tool' | 'validation';
export type StreamEvent = { event: 'start' | 'done'; turn_id: string }
  | { event: 'progress'; stage: Stage } | { event: 'final'; response: TurnResponse } | { event: 'error'; error: SafeError };
export type Capability = { capability_id: string; configured: boolean; verified: boolean; available: boolean; provenance?: Provenance | null; reason: string };
export type ConversationSummary = { scope: Scope; title: string; updated_at: string };
export type StoredTurn = { request: TurnRequest; response: TurnResponse };
export type ConversationPage = { items: ConversationSummary[]; next_cursor?: string | null };
export type ConversationDetail = { conversation: ConversationSummary; turns: StoredTurn[]; next_cursor?: string | null };
export type CancelStatus = 'cancelled' | 'already_final';

type HttpContracts = {
  Capabilities: { items: Capability[] }; DemoSessionResponse: { actor: Actor; session_token: string; expires_at: string };
  ConversationPage: ConversationPage; ConversationDetail: ConversationDetail; CancelResult: { turn_id: string; status: CancelStatus };
  ErrorEnvelope: { error: SafeError }; TurnRequest: TurnRequest; TurnResponse: TurnResponse;
};
const ajv = new Ajv2020({ strictSchema: false, strictTypes: false });
addFormats(ajv);
const httpSchemaId = 'urn:tommy:studio:http';
ajv.addSchema({ components: openapi.components }, httpSchemaId);
const httpValidators = new Map<keyof HttpContracts, ReturnType<typeof ajv.compile>>();
const isAction = ajv.compile<Action>(actionSchema);
const isStreamEvent = ajv.compile<StreamEvent>(streamSchema);
const isGuideProgress = ajv.compile<{ actor_id: string; course_id: string; version: string; provenance: Provenance; revision: number; completed?: GuideEvidence[] }>(progressSchema);

export function httpContract<K extends keyof HttpContracts>(name: K, value: unknown): HttpContracts[K] | null {
  let validate = httpValidators.get(name);
  if (!validate) {
    validate = ajv.compile({ $ref: `${httpSchemaId}#/components/schemas/${name}` });
    httpValidators.set(name, validate);
  }
  return validate(value) ? value as HttpContracts[K] : null;
}

export const sameScope = (a: Scope, b: Scope) => a.conversation_id === b.conversation_id &&
  (a.project_id ?? null) === (b.project_id ?? null) && a.revision === b.revision;

export function parseTurnResponse(raw: unknown): TurnResponse | null {
  const result = httpContract('TurnResponse', raw);
  if (!result) return null;
  const target = result.guide?.step?.target_action;
  const actions = [...result.actions ?? [], ...(target ? [target] : [])];
  if (result.provenance === 'VERIFIED' && result.sources?.some(source => source.kind === 'fixture')) return null;
  if (actions.some(action => !sameScope(action.scope, result.scope) || action.provenance !== result.provenance)) return null;
  if (actions.length && result.status !== 'ok' && result.status !== 'partial') return null;
  if ((result.status === 'error' || result.status === 'cancelled') && !result.error) return null;
  if (result.facts?.some(fact => (fact.state === 'known' && fact.value === null) ||
    ((fact.state === 'missing' || fact.state === 'unsupported') && fact.value !== null))) return null;
  return result;
}

export const parseStreamEvent = (raw: unknown) => isStreamEvent(raw) ? raw : null;

export function parseAction(raw: unknown): Action | null {
  if (!isAction(raw) || !registry.actions.includes(raw.type)) return null;
  if ('screen_id' in raw.data && !registry.screens.includes(raw.data.screen_id)) return null;
  if (raw.type === 'HIGHLIGHT_ELEMENT' && !registry.elements.includes(raw.data.element_id)) return null;
  return raw;
}

export function guideEvidence(guide: GuideView, response: TurnResponse, actorId: string, raw: unknown): GuideEvidence[] {
  if (!isGuideProgress(raw) || raw.actor_id !== actorId || raw.course_id !== guide.course_id || raw.version !== guide.version ||
      raw.provenance !== response.provenance || raw.revision !== guide.progress_revision) return [];
  return (raw.completed ?? []).filter(evidence => sameScope(evidence.scope, response.scope) &&
    guide.completed_step_ids?.includes(evidence.step_id) && (evidence.kind === 'demo_event') === (response.provenance === 'DEMO') &&
    evidence.source_ids.every(id => response.sources?.some(source => source.source_id === id && source.applicability === 'CURRENT')));
}

const dateFormat = new Intl.DateTimeFormat('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh', dateStyle: 'short', timeStyle: 'short' });
export function localDate(value: string) {
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? dateFormat.format(parsed) : 'Thời điểm chưa xác định';
}
export const screenLabels = {
  overview: 'Tổng quan', projects: 'Dự án', timeline: 'Tiến độ', alignment: 'Đối chiếu tuyến', incidents: 'Sự cố',
  ai_review: 'Rà soát AI', surveys: 'Khảo sát', fast_track: 'Xử lý nhanh', repair_proposals: 'Đề xuất sửa chữa',
  field_tasks: 'Công việc hiện trường', acceptance: 'Nghiệm thu', map: 'Bản đồ', reports: 'Báo cáo',
};
