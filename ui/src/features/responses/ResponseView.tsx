import { memo, useEffect, useId, useMemo, useRef, useState } from 'react';
import { activateAction, actionUnavailable } from './actions.js';
import type { ActionPolicy, ActionResult } from './actions.js';
import { localDate, parseTurnResponse } from './contract.js';
import type { Action, Fact } from './contract.js';
import { GuidePanel } from './GuidePanel.js';

const unitLabels = { count: '', m: ' m', km: ' km', s: ' giây', min: ' phút', percent: '%', ratio: '', status: '', text: '', bool: '' };
const formatNumber = new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 4 });
export function metricValue(fact: Fact) {
  if (fact.value === null) return 'Chưa có dữ liệu';
  if (typeof fact.value === 'boolean') return fact.value ? 'Có' : 'Không';
  return typeof fact.value === 'number' ? `${formatNumber.format(fact.value)}${unitLabels[fact.unit]}` : fact.value;
}

const statusLabels = { ok: null, partial: 'Kết quả một phần', clarification: 'Cần bổ sung thông tin', unsupported: 'Chưa hỗ trợ', error: 'Không thể hoàn tất', cancelled: 'Lượt gửi đã hủy' };
const factStates = { known: null, partial: 'Một phần', stale: 'Dữ liệu cũ', missing: 'Thiếu dữ liệu', unsupported: 'Chưa hỗ trợ' };
const applicabilityLabels = { CURRENT: 'Hiện hành', PROPOSED: 'Đề xuất', UNKNOWN: 'Chưa xác minh' };
const kindLabels = { document: 'Tài liệu', api: 'API', routing: 'Định tuyến', fixture: 'Dữ liệu mẫu' };

function ActionControl({ action, current }: { action: Action; current: () => ActionPolicy | null }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const [result, setResult] = useState<ActionResult>();
  const [busy, setBusy] = useState(false);
  const id = useId();
  const reason = actionUnavailable(action, current());
  useEffect(() => {
    if (result?.kind === 'draft' && !dialog.current?.open) dialog.current?.showModal();
  }, [result]);

  async function run() {
    setBusy(true);
    const clipboard = navigator.clipboard;
    const next = await activateAction(action, current, clipboard?.writeText.bind(clipboard));
    setResult(next);
    setBusy(false);
  }

  return <div className="action-control">
    <button ref={button} type="button" className="button secondary" disabled={Boolean(reason) || busy} onClick={() => void run()}
      aria-describedby={reason ? `${id}-reason` : undefined}>{action.label}</button>
    {reason && <small className="action-feedback" id={`${id}-reason`}>{reason}</small>}
    <span className="action-feedback" role="status">{result && result.kind !== 'draft' ? result.message : ''}</span>
    {result?.kind === 'draft' && <dialog ref={dialog} className="draft-dialog" aria-labelledby={`${id}-title`} onClose={() => {
      setResult(undefined);
      button.current?.focus();
    }}>
      <h2 id={`${id}-title`}>{result.title}</h2>
      <p className="muted">Bản nháp để xem lại</p>
      <p className="model-text">{result.notes}</p>
      <button type="button" className="button primary" onClick={() => dialog.current?.close()}>Đóng bản nháp</button>
    </dialog>}
  </div>;
}

export const ResponseView = memo(function ResponseView({ response: input, activePolicy, actorId, progress, onContinue, busy }: {
  response: unknown; activePolicy: () => ActionPolicy | null; actorId?: string; progress?: unknown; onContinue?: () => void; busy?: boolean;
}) {
  const response = useMemo(() => parseTurnResponse(input), [input]);
  if (!response) return <p className="state-message" role="status">Tommy trả dữ liệu không đúng hợp đồng.</p>;
  const { status, message, facts, sources, guide, actions, warnings } = response;
  const guideAction = guide?.step?.target_action;
  const remainingActions = actions?.filter(action => action.action_id !== guideAction?.action_id);
  return <article className="turn-response" aria-label="Phản hồi Tommy">
    <header className="response-heading"><strong>Tommy</strong><span className="muted">{response.provenance === 'DEMO' ? 'DEMO' : 'Đã xác minh'} · <time dateTime={response.as_of}>{localDate(response.as_of)}</time></span></header>
    {statusLabels[status] && <p className="response-status">{statusLabels[status]}</p>}
    <p className="model-text">{message}</p>
    {response.error && response.error.safe_message !== message && <p className="muted">{response.error.safe_message}</p>}
    {Boolean(facts?.length) && <dl className="fact-list" aria-label="Số liệu và trạng thái">{facts?.map(fact => <div key={fact.fact_id}>
      <dt>{fact.label}</dt><dd>{metricValue(fact)}{factStates[fact.state] && <small>{factStates[fact.state]}</small>}</dd>
    </div>)}</dl>}
    {guide && <GuidePanel guide={guide} response={response} actorId={actorId} progress={progress} action={guideAction &&
      <ActionControl action={guideAction} current={activePolicy} />} onContinue={onContinue} busy={busy} />}
    {Boolean(warnings?.length) && <ul className="warnings" aria-label="Lưu ý">{warnings?.map((warning, index) => <li key={index}>{warning}</li>)}</ul>}
    {Boolean(remainingActions?.length) && <div className="response-actions">{remainingActions?.map(action => <ActionControl key={action.action_id} action={action} current={activePolicy} />)}</div>}
    {Boolean(sources?.length) && <details className="sources">
      <summary>Nguồn tham chiếu · {sources?.length}</summary>
      <ul>{sources?.map((source, index) => <li key={`${source.source_id}-${index}`}>
        <strong>{source.locator}</strong>
        <span>{kindLabels[source.kind]} · {source.version} · {applicabilityLabels[source.applicability]} · <time dateTime={source.timestamp}>{localDate(source.timestamp)}</time></span>
      </li>)}</ul>
    </details>}
  </article>;
});
