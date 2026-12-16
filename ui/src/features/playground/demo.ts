import type { Action, Fact, GuideView, Scope, Source, TurnRequest, TurnResponse } from '../responses/contract.js';

export const demoProjects = [
  { id: 'demo-project-a', name: 'Tuyến thử nghiệm A' },
  { id: 'demo-project-b', name: 'Tuyến thử nghiệm B' },
];
const timestamp = '2026-12-16T00:00:00Z';
const completedStep = 'project-scope-reviewed';

export function demonstrationEvidence(response: TurnResponse, actorId: string) {
  const guide = response.guide;
  if (!guide || response.provenance !== 'DEMO') return undefined;
  return { actor_id: actorId, course_id: guide.course_id, version: guide.version, provenance: 'DEMO', revision: guide.progress_revision,
    completed: [{ evidence_id: 'demo-project-event', step_id: completedStep, kind: 'demo_event', scope: response.scope,
      observed_at: timestamp, source_ids: ['demo-studio-record'] }] };
}

export function demonstration(request: TurnRequest, turnId: string): TurnResponse {
  const scope: Scope = { conversation_id: request.conversation_id, project_id: request.context?.project_id ?? null, revision: request.context?.revision ?? 0 };
  const source: Source = { source_id: 'demo-studio-record', version: '1.0.0', locator: 'fixture:studio/sample-01', kind: 'fixture', timestamp, applicability: 'CURRENT' };
  const base = { scope, provenance: 'DEMO' as const, expires_at: '2099-01-01T00:00:00Z', evidence_ids: [source.source_id] };
  const navigate: Action = { ...base, action_id: 'demo-open-overview', type: 'NAVIGATE', label: 'Xem màn tổng quan', data: { screen_id: 'overview' } };
  const handoff = 'Bàn giao thử nghiệm cho đội hiện trường\nĐối chiếu mã hồ sơ trong RoadGuard. Kiểm tra chứng cứ và xác nhận trạng thái bằng phiên có quyền.';
  const copy: Action = { ...base, action_id: 'demo-copy-handoff', type: 'COPY_CONTENT', label: 'Sao chép bàn giao', data: { content: handoff } };
  const draft: Action = { ...base, action_id: 'demo-draft', type: 'PREFILL_FORM', label: 'Xem bản nháp', data: { screen_id: 'field_tasks', draft_title: 'Bàn giao hồ sơ thử nghiệm', draft_notes: handoff, draft_only: true } };
  const facts: Fact[] = [
    { fact_id: 'demo-verified', label: 'Hồ sơ đã đối chiếu', value: 0, unit: 'count', state: 'known', evidence_id: source.source_id },
    { fact_id: 'demo-field', label: 'Kết quả hiện trường', value: null, unit: 'status', state: 'missing', evidence_id: source.source_id },
  ];
  const guide: GuideView = { course_id: 'studio-context', version: '1.0.0', progress_revision: 1, completed_step_ids: [completedStep], step: {
    step_id: 'review-overview', title: 'Đối chiếu thông tin dự án', instruction: 'Mở tổng quan và kiểm tra mã dự án trước khi chuẩn bị bàn giao từ Web sang Mobile.',
    precondition: { kind: 'demo_event', predicate_id: 'project-selected', description: 'Đã chọn dự án trong phiên DEMO.' },
    completion_criterion: { kind: 'demo_event', predicate_id: 'overview-confirmed', description: 'Có sự kiện DEMO xác nhận mã dự án được đối chiếu.' },
    target_action: navigate, source_ids: [source.source_id],
  } };
  // The demo is deterministic and makes no inference about a user-supplied project or task.
  const common = { turn_id: turnId, trace_id: `trace-${turnId}`, scope, provenance: 'DEMO' as const, sources: [source], as_of: timestamp,
    usage: { model_attempts: 0, model_successes: 0 } };
  const message = request.message.toLocaleLowerCase('vi');
  if (!scope.project_id) return { ...common, status: 'clarification', message: 'Sếp chọn dự án minh họa trong phần Ngữ cảnh để xem phản hồi mẫu nhé.' };
  if (/định tuyến|chỉ đường|duyệt thay|xóa|gửi thông báo/u.test(message)) {
    return { ...common, status: 'unsupported', message: 'Phiên DEMO chỉ có mẫu đọc hồ sơ, hướng dẫn và chuẩn bị bàn giao.' };
  }
  if (request.mode === 'guide') return { ...common, status: 'ok', message: 'Em có một bước mẫu để sếp kiểm tra đúng dự án trước khi bàn giao.', guide };
  if (/soạn|bàn giao/u.test(message)) return { ...common, status: 'ok', message: 'Em đã chuẩn bị nội dung bàn giao mẫu để sếp xem lại và sao chép khi cần.', actions: [draft, copy] };
  return { ...common, status: 'partial', message: 'Đây là mẫu tóm tắt hồ sơ. Bộ dữ liệu minh họa chưa có kết quả hiện trường.', facts, actions: [navigate, copy], warnings: ['Các số liệu thuộc dự án thử nghiệm.'] };
}
