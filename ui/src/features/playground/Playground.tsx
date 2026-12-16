import { memo, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import type { FormEvent, KeyboardEvent } from 'react';
import { BrandMark, Icon } from '../../icons.js';
import { sameScope, screenLabels } from '../responses/contract.js';
import type { Role, ScreenId, Stage, StoredTurn } from '../responses/contract.js';
import { ResponseView } from '../responses/ResponseView.js';
import { demoProjects } from './demo.js';
import { modeLabels, modes, roleLabels, samplesFor } from './prompts.js';
import { localApi, previewSession, StudioError } from './transport.js';
import type { StudioSession } from './transport.js';
import { StudioController } from './turnState.js';

type LocalApi = ReturnType<typeof localApi>;
const stages: Record<Stage, string> = { context: 'Đang kiểm tra ngữ cảnh', retrieval: 'Đang tìm nguồn tham chiếu', model: 'Đang chuẩn bị phản hồi', tool: 'Đang đọc dữ liệu', validation: 'Đang kiểm tra phản hồi' };
const promptIcons = ['chart', 'list', 'file', 'handoff'];

export function StudioSidebar({ children, labHref, lab = false }: { children?: React.ReactNode; labHref?: string; lab?: boolean }) {
  return <>
    <a className="brand" href="/" aria-label="Tommy Studio"><BrandMark /><span><strong>Tommy Studio</strong><small>RoadGuard · Hoàng Hải</small></span></a>
    <nav className="studio-nav" aria-label="Không gian làm việc">
      <a href="/" aria-current={lab ? undefined : 'page'}><Icon name="home" />Playground</a>
      {labHref && <a href={labHref} aria-current={lab ? 'page' : undefined}><Icon name="lab" />Developer Lab</a>}
    </nav>
    {children}
    <p className="rail-footer"><span>Hoàng Hải</span><small>Không gian làm việc cục bộ</small></p>
  </>;
}

function SessionDialog({ dialog, api, canPreview, onSession, onClose }: { dialog: React.RefObject<HTMLDialogElement | null>; api: LocalApi;
  canPreview: boolean; onSession: (session: StudioSession) => void; onClose: () => void;
}) {
  const [role, setRole] = useState<Role>('PM');
  const [error, setError] = useState('');
  const [waiting, setWaiting] = useState(false);
  const current = useRef<AbortController | null>(null);

  async function connectServer() {
    if (current.current) return;
    const abort = new AbortController();
    current.current = abort;
    setWaiting(true);
    setError('');
    try {
      const session = await api.demo(role, abort.signal);
      if (!abort.signal.aborted) { onSession(session); dialog.current?.close(); }
    } catch (failure) {
      if (!abort.signal.aborted) setError(failure instanceof StudioError ? failure.message : 'Không mở được phiên Tommy.');
    } finally {
      if (current.current === abort) { current.current = null; setWaiting(false); }
    }
  }

  return <dialog ref={dialog} className="session-dialog" aria-labelledby="session-heading" onClose={() => {
    current.current?.abort();
    current.current = null;
    setWaiting(false);
    setError('');
    onClose();
  }}>
    <div className="dialog-heading"><h2 id="session-heading">Mở phiên DEMO</h2><button className="button icon-button" type="button" aria-label="Đóng cửa sổ phiên" onClick={() => dialog.current?.close()}><Icon name="close" /></button></div>
    <p>Chọn vai trò PM hoặc SUP cho phiên mô phỏng. Phiên do dịch vụ cấp chỉ mở khi API cục bộ cho phép.</p>
    <label className="field-label" htmlFor="demo-role">Vai trò mô phỏng</label>
    <select id="demo-role" value={role} onChange={event => setRole(event.target.value as Role)} disabled={waiting}>
      <option value="PM">PM · {roleLabels.PM}</option><option value="SUP">SUP · {roleLabels.SUP}</option>
    </select>
    <p className="dialog-status" role="status">{error || (waiting ? 'Đang chờ dịch vụ Tommy cấp phiên…' : '')}</p>
    <div className="dialog-actions">
      {api.configured && <button className="button secondary" type="button" onClick={() => void connectServer()} disabled={waiting}>Xin phiên từ Tommy</button>}
      {canPreview && <button className="button primary" type="button" disabled={waiting} onClick={() => { onSession(previewSession(role)); dialog.current?.close(); }}>Dùng dữ liệu mẫu</button>}
    </div>
  </dialog>;
}

const TurnEntry = memo(function TurnEntry({ entry, controller, busy }: { entry: StoredTurn; controller: StudioController; busy: boolean }) {
  const session = controller.session;
  const activePolicy = () => {
    const state = controller.snapshot();
    if (!session || state.revoked || !sameScope(state.activeScope, entry.response.scope)) return null;
    return { scope: state.activeScope, provenance: session.actor.demo ? 'DEMO' as const : 'VERIFIED' as const,
      preview: session.preview, response: entry.response };
  };
  return <li className="turn-entry">
    <div className="user-message"><span className="sr-only">Câu hỏi · {modeLabels[entry.request.mode]}</span><p>{entry.request.message}</p></div>
    <ResponseView response={entry.response} activePolicy={activePolicy} actorId={session?.actor.actor_id}
      progress={session?.guideProgress?.(entry.response)} busy={busy}
      onContinue={entry.response.guide ? () => {
        const { guide } = entry.response;
        const stepDone = guide?.step && guide.completed_step_ids?.includes(guide.step.step_id);
        controller.setMode('guide');
        void controller.submit(stepDone ? `Tiếp tục hướng dẫn ${guide.course_id}.` : `Kiểm tra tiến độ hướng dẫn ${guide?.course_id}.`, 'guide');
      } : undefined} />
  </li>;
});

export function Playground({ api, canPreview, labHref, dark, toggleTheme }: { api: LocalApi; canPreview: boolean; labHref?: string;
  dark: boolean; toggleTheme: () => void;
}) {
  const [controller, setController] = useState(() => new StudioController(null));
  const [connection, setConnection] = useState(api.configured ? 'Đang kiểm tra API Tommy…' : 'API Tommy chưa cấu hình');
  const state = useSyncExternalStore(controller.subscribe, controller.snapshot);
  const session = controller.session;
  const actor = session?.actor;
  const canChooseDemo = (!actor || actor.demo) && (canPreview || api.configured);
  const composer = useRef<HTMLTextAreaElement>(null);
  const thread = useRef<HTMLDivElement>(null);
  const sessionDialog = useRef<HTMLDialogElement>(null);
  const menuDialog = useRef<HTMLDialogElement>(null);
  const sessionInvoker = useRef<HTMLElement | null>(null);
  const menuButton = useRef<HTMLButtonElement>(null);
  const contextPanel = useRef<HTMLDetailsElement>(null);
  const priorEntries = useRef(0);
  const [answerAnnouncement, setAnswerAnnouncement] = useState('');
  const scopeError = state.revoked;
  const room = controller.history();
  const currentSample = samplesFor(actor?.role ?? 'PM', state.mode);
  const hasThread = state.entries.length > 0 || Boolean(state.pending);
  const connected = Boolean(session && !session.unavailable && !scopeError);

  useEffect(() => {
    const abort = new AbortController();
    void api.connect(abort.signal).then(result => {
      if (!abort.signal.aborted) setConnection(result.kind === 'available' ? 'API Tommy cục bộ' : result.message);
    });
    return () => abort.abort();
  }, [api]);
  useEffect(() => () => controller.dispose(), [controller]);
  useEffect(() => {
    if (session?.transport.list) void controller.loadHistory();
  }, [controller, session, state.context.project_id]);
  useEffect(() => {
    const media = window.matchMedia('(min-width: 1060px)');
    const sync = () => { if (contextPanel.current) contextPanel.current.open = media.matches; };
    sync();
    media.addEventListener('change', sync);
    return () => media.removeEventListener('change', sync);
  }, []);
  useEffect(() => {
    const count = state.entries.length;
    if ((state.pending || count > priorEntries.current) && thread.current) thread.current.scrollTop = thread.current.scrollHeight;
    if (count > priorEntries.current && !state.pending) setAnswerAnnouncement(`Tommy đã trả lời lượt ${count}.`);
    if (count === 0) setAnswerAnnouncement('');
    priorEntries.current = count;
  }, [state.entries.length, state.pending]);

  function openSession() {
    sessionInvoker.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    sessionDialog.current?.showModal();
  }

  function newConversation() {
    controller.newConversation();
    menuDialog.current?.close();
    composer.current?.focus();
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void controller.submit();
    composer.current?.focus();
  }

  function keyboard(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key !== 'Enter' || event.shiftKey || event.ctrlKey || event.altKey || event.metaKey ||
      event.nativeEvent.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    if (connected && !state.pending && !state.historyBusy && state.draft.trim()) event.currentTarget.form?.requestSubmit();
  }

  const sidebar = <StudioSidebar labHref={labHref}>
    <button type="button" className="rail-new" disabled={scopeError} onClick={newConversation}><Icon name="plus" />Cuộc trò chuyện mới</button>
    <section className="history" aria-label="Lịch sử cuộc trò chuyện">
      <h2><Icon name="clock" size={16} /> Lịch sử trong ngữ cảnh</h2>
      {!room.length && <p>{state.historyBusy ? 'Đang tải lịch sử…' : 'Chưa có cuộc trò chuyện.'}</p>}
      <ul>{room.map(item => <li key={item.id}><button type="button" title={item.title} aria-current={item.id === state.activeScope.conversation_id ? 'true' : undefined}
        disabled={Boolean(state.pending) || state.historyBusy} onClick={() => {
          menuDialog.current?.close();
          void controller.resume(item.id).then(() => composer.current?.focus());
        }}>{item.title}</button></li>)}</ul>
      {state.historyCursor && <button type="button" className="rail-more" disabled={state.historyBusy} onClick={() => void controller.loadHistory(true)}>Xem thêm lịch sử</button>}
    </section>
  </StudioSidebar>;

  return <div className="studio-shell">
    <a className="skip-link" href="#main-content">Đến nội dung chính</a>
    <aside className="studio-sidebar">{sidebar}</aside>
    <dialog ref={menuDialog} className="mobile-menu" aria-label="Điều hướng Studio" onClose={() => {
      if (document.activeElement === document.body) menuButton.current?.focus();
    }}><button className="button icon-button menu-close" type="button" aria-label="Đóng điều hướng" onClick={() => menuDialog.current?.close()}><Icon name="close" /></button>{sidebar}</dialog>
    <div className="studio-workspace">
      <header className="studio-header">
        <button ref={menuButton} type="button" className="button icon-button mobile-nav-trigger" aria-label="Mở điều hướng" onClick={() => menuDialog.current?.showModal()}><Icon name="menu" /></button>
        <div className="studio-title"><h1>Playground</h1><span>{session?.preview ? 'Mô phỏng cục bộ' : 'Tommy Studio'}</span></div>
        <div className="header-controls">
          <span className={`connection-badge${session?.actor.demo ? ' is-demo' : ''}`}><span aria-hidden="true" />{scopeError ? 'Phiên hết hiệu lực' : session?.actor.demo ? 'DEMO' : 'Chưa có phiên'}</span>
          <button className="button icon-button theme-control" type="button" aria-label={dark ? 'Bật giao diện sáng' : 'Bật giao diện tối'} onClick={toggleTheme}><Icon name={dark ? 'sun' : 'moon'} /></button>
        </div>
      </header>
      <div className="workspace-grid">
        <main className="conversation" id="main-content" tabIndex={-1}>
          <div className="conversation-toolbar">
            <div className="mode-toggle" role="group" aria-label="Chế độ Tommy">{modes.map(mode => <button key={mode} type="button" aria-pressed={state.mode === mode}
              onClick={() => controller.setMode(mode)}><Icon name={mode} size={17} />{modeLabels[mode]}</button>)}</div>
            <span className="toolbar-role">{actor ? `${actor.role} · ${roleLabels[actor.role]}` : 'Dành cho PM và SUP'}</span>
          </div>
          <div className="conversation-scroll" ref={thread}>
            {!hasThread && <section className="welcome" aria-labelledby="welcome-title">
              <BrandMark />
              <div className="welcome-heading"><h2 id="welcome-title">{actor ? `Chào sếp ${actor.display_name}.` : 'Làm việc cùng Tommy.'}</h2>
                <p>{state.mode === 'guide' ? 'Đi từng bước qua công việc RoadGuard và kiểm tra chứng cứ hoàn thành.' : 'Tóm tắt hồ sơ, xem nguồn dữ liệu và chuẩn bị nội dung bàn giao.'}</p>
              </div>
              {!actor && canChooseDemo && <button className="button primary welcome-action" type="button" onClick={openSession}>Mở phiên DEMO<Icon name="arrow" size={17} /></button>}
              <h3>Gợi ý câu hỏi{!actor ? ' · PM' : ''}</h3>
              <div className="prompt-grid">{currentSample.map(({ title, prompt }, index) => <button type="button" key={title} className="prompt-chip"
                onClick={() => { controller.edit(prompt); composer.current?.focus(); }}><span className="prompt-icon"><Icon name={promptIcons[index]} size={19} /></span><span>{title}</span><Icon name="arrow" size={17} /></button>)}</div>
            </section>}
            {hasThread && <section className="thread" aria-label="Cuộc trò chuyện hiện tại">
              {state.turnsCursor && <button className="button secondary" type="button" disabled={state.historyBusy} onClick={() => void controller.resume(state.activeScope.conversation_id, true)}>Tải các lượt trước</button>}
              <ol>{state.entries.map(entry => <TurnEntry key={entry.response.turn_id} entry={entry} controller={controller}
                busy={Boolean(entry.response.guide && (state.pending || state.historyBusy))} />)}</ol>
              {state.pending && <div className="pending-turn"><div className="user-message"><span className="sr-only">Câu hỏi đang gửi</span><p>{state.pending.request.message}</p></div>
                <p className="pending-stage"><span className="pending-dot" aria-hidden="true" />{state.pending.stage ? stages[state.pending.stage] : 'Đang kết nối Tommy'}…</p></div>}
            </section>}
          </div>
          <div className="composer-area">
            <div className="sr-only" role="status">{state.pending ? 'Đang xử lý lượt gửi.' : answerAnnouncement}</div>
            {(state.error || state.notice || session?.unavailable) && <div className="composer-status" role="status"><span>{state.error?.message ?? (state.notice || session?.unavailable)}</span>
              {state.canRetry && <button type="button" className="button secondary" onClick={() => void controller.retry()}>Thử lại lượt gửi</button>}</div>}
            <form className="composer" onSubmit={submit}>
              <label htmlFor="chat-input" className="sr-only">Tin nhắn cho Tommy</label>
              <div className="composer-field"><textarea id="chat-input" ref={composer} name="message" rows={2} maxLength={4000} value={state.draft}
                placeholder={state.mode === 'guide' ? 'Sếp muốn được hướng dẫn việc gì?' : 'Sếp muốn xem thông tin nào?'}
                onChange={event => controller.edit(event.target.value)} onKeyDown={keyboard} aria-describedby="composer-help" />
                {state.pending ? <button className="button send-button" type="button" onClick={() => { void controller.cancel(); composer.current?.focus(); }} aria-label="Hủy lượt gửi"><Icon name="stop" /></button>
                  : <button className="button send-button" type="submit" disabled={!connected || !state.draft.trim() || state.historyBusy} aria-label="Gửi tin nhắn"><Icon name="up" /></button>}</div>
              <div className="composer-help" id="composer-help"><span>{session?.preview ? 'Dữ liệu minh họa · AI đã tắt' : !actor ? 'Cần mở phiên để gửi' : connection}</span><span><kbd>Enter</kbd> gửi <span aria-hidden="true">·</span> <kbd>Shift + Enter</kbd> xuống dòng</span></div>
            </form>
          </div>
        </main>
        <aside className="context-side" aria-label="Thông tin phiên và ngữ cảnh">
          <details ref={contextPanel} className="context-panel">
            <summary><Icon name="context" size={19} /><span>Ngữ cảnh</span><Icon name="chevron" size={16} /></summary>
            <div className="context-fields">
              <label className="field-label" htmlFor="context-project">Dự án</label>
              <select id="context-project" disabled={!actor || scopeError} value={state.context.project_id ?? ''}
                onChange={event => controller.changeContext({ project_id: event.target.value || null })}>
                <option value="">Chưa chọn dự án</option>
                {actor?.permitted_project_ids.map(id => <option key={id} value={id}>{demoProjects.find(project => session?.preview && project.id === id)?.name ?? id}</option>)}
              </select>
              <label className="field-label" htmlFor="context-screen">Màn hình</label>
              <select id="context-screen" disabled={!session?.preview} value={state.context.screen_id ?? ''}
                onChange={event => controller.changeContext({ screen_id: (event.target.value || null) as ScreenId | null })}>
                <option value="">Chưa có màn hình</option>
                {Object.entries(screenLabels).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
              </select>
              <dl className="context-meta"><div><dt>Hồ sơ</dt><dd>{state.context.entity_id ?? 'Chưa chọn'}</dd></div></dl>
              <p className="context-hint">{session?.preview ? 'Ngữ cảnh chọn thủ công cho dữ liệu mẫu.' : 'Studio chưa nhận ngữ cảnh điều hướng từ RoadGuard.'}</p>
            </div>
            <div className="context-session">
              <h2>Phiên làm việc</h2>
              <p>{actor ? `${actor.display_name} · ${actor.role}` : connection}</p>
              {actor?.demo && <p className="context-hint">{session?.preview ? 'DEMO · dữ liệu mẫu cục bộ' : 'DEMO · phiên do Tommy cấp'}</p>}
              {canChooseDemo && <button className="button secondary" type="button" onClick={openSession}>{actor ? 'Đổi phiên DEMO' : 'Chọn phiên DEMO'}</button>}
            </div>
          </details>
        </aside>
      </div>
    </div>
    <SessionDialog dialog={sessionDialog} api={api} canPreview={canPreview} onSession={next => setController(new StudioController(next))} onClose={() => {
      if (sessionInvoker.current?.isConnected) sessionInvoker.current.focus();
      else composer.current?.focus();
    }} />
  </div>;
}
