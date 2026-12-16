import type { ReactNode } from 'react';
import { guideEvidence, localDate } from './contract.js';
import type { GuideView, TurnResponse } from './contract.js';

export function GuidePanel({ guide, response, actorId, progress, action, onContinue, busy }: {
  guide: GuideView; response: TurnResponse; actorId?: string; progress?: unknown; action?: ReactNode; onContinue?: () => void; busy?: boolean;
}) {
  const { step } = guide;
  const completed = new Set(guide.completed_step_ids ?? []);
  const evidence = actorId ? guideEvidence(guide, response, actorId, progress) : [];
  const currentDone = step && completed.has(step.step_id);
  const threshold = step ? 'Kiểm tra lại tiến độ' : 'Tiếp tục hướng dẫn';
  return (
    <section className="guide-panel" aria-label="Tiến độ hướng dẫn">
      <div className="guide-heading">
        <div><span className="muted">Bước hiện tại</span><h3>{step?.title ?? 'Chưa có bước tiếp theo'}</h3></div>
        <span className="state-label">{currentDone ? 'Đã xác nhận' : completed.size ? `${completed.size} bước đã xác nhận` : 'Chưa có bước xác nhận'}</span>
      </div>
      {step && <>
        <p className="model-text">{step.instruction}</p>
        <dl className="guide-criteria">
          {step.precondition && <div><dt>Điều kiện trước</dt><dd>{step.precondition.description}</dd></div>}
          <div><dt>Chứng cứ cần có</dt><dd>{step.completion_criterion.description}</dd></div>
        </dl>
        {evidence.length > 0 && <ul className="evidence-list">{evidence.map(item => <li key={item.evidence_id}>
          {item.step_id} · {item.source_ids.join(', ')} · <time dateTime={item.observed_at}>{localDate(item.observed_at)}</time>
        </li>)}</ul>}
        {currentDone && !evidence.some(item => item.step_id === step.step_id) && <p className="muted">Dịch vụ đã ghi nhận bước này. Chưa cung cấp chi tiết chứng cứ.</p>}
        {!currentDone && <p className="muted">Tiến độ cập nhật khi dịch vụ xác nhận chứng cứ.</p>}
      </>}
      <div className="response-actions">
        {action}
        {onContinue && <button type="button" className="button secondary" onClick={onContinue} disabled={busy}>{currentDone ? 'Xem bước tiếp theo' : threshold}</button>}
      </div>
    </section>
  );
}
