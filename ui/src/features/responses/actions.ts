import { parseAction, sameScope, screenLabels } from './contract.js';
import type { Action, Provenance, Scope, TurnResponse } from './contract.js';

type TrustedActionAdapter = {
  allowedTypes: readonly Action['type'][];
  revalidate: (action: Action) => Promise<boolean>;
};
export type ActionPolicy = { scope: Scope; provenance: Provenance; preview: boolean; response: TurnResponse; adapter?: TrustedActionAdapter };
export type ActionResult = { kind: 'blocked' | 'copied' | 'preview'; message: string }
  | { kind: 'draft'; title: string; notes: string };

const previewTypes: readonly Action['type'][] = ['NAVIGATE', 'OPEN_ENTITY', 'HIGHLIGHT_ELEMENT', 'COPY_CONTENT', 'PREFILL_FORM'];
const supportedTypes: readonly Action['type'][] = ['COPY_CONTENT', 'PREFILL_FORM'];

export function actionUnavailable(raw: unknown, policy: ActionPolicy | null): string | null {
  const action = parseAction(raw);
  if (!action) return 'Hành động không đúng hợp đồng Studio.';
  if (!policy || !sameScope(action.scope, policy.scope) || !sameScope(action.scope, policy.response.scope) ||
      action.provenance !== policy.provenance || action.provenance !== policy.response.provenance) return 'Ngữ cảnh của hành động đã thay đổi.';
  if (!(Date.parse(action.expires_at) > Date.now())) return 'Hành động đã hết hạn.';
  if (policy.response.status !== 'ok' && policy.response.status !== 'partial') return 'Kết quả này chưa cho phép thao tác.';
  if (!action.evidence_ids.every(id => policy.response.sources?.some(source => source.source_id === id && source.applicability === 'CURRENT'))) {
    return 'Thiếu nguồn hiện hành cho hành động.';
  }
  if (policy.preview && action.provenance === 'DEMO') {
    return previewTypes.includes(action.type) ? null : 'Studio chưa hỗ trợ xem thử thao tác này.';
  }
  if (!supportedTypes.includes(action.type)) return 'Studio chưa tích hợp thao tác này với RoadGuard.';
  return policy.adapter?.allowedTypes.includes(action.type) ? null : 'Chưa có xác nhận quyền thao tác từ dịch vụ.';
}

export function validateAction(raw: unknown, policy: ActionPolicy | null): Action | null {
  return actionUnavailable(raw, policy) ? null : parseAction(raw);
}

export async function activateAction(raw: unknown, current: () => ActionPolicy | null, writeText?: (text: string) => Promise<void>): Promise<ActionResult> {
  const policy = current();
  const action = validateAction(raw, policy);
  if (!action || !policy) return { kind: 'blocked', message: actionUnavailable(raw, policy) ?? 'Không thể thực hiện.' };
  if (!policy.preview || action.provenance !== 'DEMO') {
    try {
      if (!await policy.adapter?.revalidate(action) || !validateAction(action, current())) {
        return { kind: 'blocked', message: 'Dịch vụ chưa xác nhận hành động trong ngữ cảnh hiện tại.' };
      }
    } catch {
      return { kind: 'blocked', message: 'Không thể xác nhận quyền thao tác.' };
    }
  }
  switch (action.type) {
    case 'COPY_CONTENT':
      try {
        if (!writeText) throw new Error('Clipboard unavailable');
        await writeText(action.data.content);
        return { kind: 'copied', message: 'Đã sao chép văn bản.' };
      } catch {
        return { kind: 'blocked', message: 'Không thể truy cập bộ nhớ tạm.' };
      }
    case 'PREFILL_FORM':
      return { kind: 'draft', title: action.data.draft_title, notes: action.data.draft_notes };
    case 'NAVIGATE':
    case 'OPEN_ENTITY':
    case 'HIGHLIGHT_ELEMENT':
      return { kind: 'preview', message: `Xem thử DEMO · ${screenLabels[action.data.screen_id]}.` };
    default:
      return { kind: 'blocked', message: 'Studio chưa hỗ trợ thao tác này.' };
  }
}
