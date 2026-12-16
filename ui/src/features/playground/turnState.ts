import { httpContract, parseTurnResponse, sameScope } from '../responses/contract.js';
import type { ContextInput, Mode, Scope, Stage, StoredTurn, TurnRequest } from '../responses/contract.js';
import type { StudioSession } from './transport.js';
import { disconnected, invalidContract, StudioError } from './transportErrors.js';

export type HistoryItem = { id: string; title: string; updatedAt: string };
type Pending = { request: TurnRequest; stage?: Stage; turnId?: string };
type Snapshot = {
  mode: Mode; context: ContextInput; activeScope: Scope; draft: string; entries: StoredTurn[]; acceptedTurnId: string | null;
  pending: Pending | null; error: StudioError | null; notice: string; canRetry: boolean; revoked: boolean;
  remoteItems: HistoryItem[]; historyCursor: string | null; turnsCursor: string | null; historyBusy: boolean;
};
type Conversation = { item: HistoryItem; entries: StoredTurn[]; scope: Scope; context: ContextInput };
type Attempt = { abort: AbortController; turnId?: string; retired: boolean; cancellation?: Promise<string> };

const contextKey = (value: ContextInput) => JSON.stringify([
  value.project_id ?? null, value.screen_id ?? null, value.entity_type ?? null, value.entity_id ?? null,
  value.filter?.status_code ?? null, value.filter?.assigned_to_me ?? null,
]);

export class StudioController {
  readonly session: StudioSession | null;
  private current: Snapshot;
  private revision = 0;
  private attempt: Attempt | null = null;
  private pendingCancellation: Attempt | null = null;
  private disposed = false;
  private replay: TurnRequest | null = null;
  private historyRequest: AbortController | null = null;
  private readonly saved = new Map<string, Conversation>();
  private readonly listeners = new Set<() => void>();

  constructor(session: StudioSession | null) {
    this.session = session;
    const context = session?.initialContext ?? {};
    this.current = {
      mode: 'guide', context, activeScope: this.newScope(context), draft: '', entries: [], acceptedTurnId: null,
      pending: null, error: null, notice: '', canRetry: false, revoked: false, remoteItems: [], historyCursor: null, turnsCursor: null, historyBusy: false,
    };
  }

  readonly snapshot = () => this.current;
  readonly subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  private update(patch: Partial<Snapshot>) {
    this.current = { ...this.current, ...patch };
    this.listeners.forEach(listener => listener());
  }

  private newScope(context: ContextInput): Scope {
    return { conversation_id: crypto.randomUUID(), project_id: context.project_id ?? null, revision: ++this.revision };
  }

  private permitted(context: ContextInput) {
    return !context.project_id || this.session?.actor.permitted_project_ids.includes(context.project_id);
  }

  edit(draft: string) { this.update({ draft }); }
  setMode(mode: Mode) { this.update({ mode }); }

  changeContext(change: ContextInput) {
    const { context } = this.current;
    const next = { ...context, ...change };
    if (next.project_id !== context.project_id || next.screen_id !== context.screen_id) {
      next.entity_id = change.entity_id;
      next.entity_type = change.entity_type;
      next.filter = change.filter;
    }
    if (!this.permitted(next) || contextKey(context) === contextKey(next)) return;
    this.reset(next, true);
  }

  newConversation() { this.reset(this.current.context, false); }

  private reset(context: ContextInput, clearHistory: boolean) {
    if (this.current.revoked) return;
    this.stop();
    this.replay = null;
    this.update({ context, activeScope: this.newScope(context), entries: [], acceptedTurnId: null, draft: '', pending: null,
      error: null, notice: '', canRetry: false, historyBusy: false, turnsCursor: null,
      ...(clearHistory ? { remoteItems: [], historyCursor: null } : {}),
    });
  }

  private stop() {
    this.historyRequest?.abort();
    this.historyRequest = null;
    this.pendingCancellation = null;
    this.retireAttempt();
  }

  private retireAttempt() {
    const attempt = this.attempt;
    this.attempt = null;
    if (!attempt) return;
    attempt.retired = true;
    attempt.abort.abort();
    return this.cancelRemote(attempt);
  }

  dispose() {
    this.disposed = true;
    this.stop();
  }

  history(): HistoryItem[] {
    const context = contextKey(this.current.context);
    const matched = [...this.saved.values()].filter(entry => contextKey(entry.context) === context).map(entry => entry.item);
    const items = new Map([...this.current.remoteItems, ...matched].map(item => [item.id, item]));
    return [...items.values()].sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
  }

  private remember(entries: StoredTurn[], scope: Scope, context: ContextInput, title?: string) {
    if (!entries.length) return;
    const id = scope.conversation_id;
    const item = { id, title: title ?? this.saved.get(id)?.item.title ?? entries[0].request.message.trim().slice(0, 70), updatedAt: new Date().toISOString() };
    this.saved.set(id, { item, entries, scope, context });
  }

  async loadHistory(more = false) {
    const list = this.session?.transport.list;
    if (!list || this.session?.unavailable || this.current.revoked || this.current.historyBusy || (more && !this.current.historyCursor)) return;
    const { project_id } = this.current.activeScope;
    const abort = new AbortController();
    this.historyRequest = abort;
    this.update({ historyBusy: true });
    try {
      const page = await list(abort.signal, more ? this.current.historyCursor ?? undefined : undefined);
      if (this.historyRequest !== abort) return;
      const items = page.items.filter(item => (item.scope.project_id ?? null) === (project_id ?? null));
      this.update({ remoteItems: [...(more ? this.current.remoteItems : []), ...items.map(item => ({ id: item.scope.conversation_id, title: item.title, updatedAt: item.updated_at }))], historyCursor: page.next_cursor ?? null });
    } catch (error) { this.historyError(abort, error); }
    finally { this.finishHistory(abort); }
  }

  private historyError(abort: AbortController, error: unknown) {
    if (this.historyRequest !== abort) return;
    if (error instanceof StudioError && error.kind === 'unauthorized') this.revoke(error);
    else this.update({ notice: error instanceof StudioError ? error.message : 'Không thể tải lịch sử.' });
  }

  private finishHistory(abort: AbortController) {
    if (this.historyRequest === abort) {
      this.historyRequest = null;
      this.update({ historyBusy: false });
    }
  }

  async resume(id: string, older = false) {
    if (this.current.revoked || this.current.pending || this.current.historyBusy || !this.history().some(item => item.id === id)) return;
    this.pendingCancellation = null;
    const saved = this.saved.get(id);
    if (this.session?.preview && saved) {
      this.replay = null;
      this.update({ activeScope: saved.scope, context: saved.context, entries: saved.entries, acceptedTurnId: saved.entries.at(-1)?.response.turn_id ?? null,
        draft: '', error: null, notice: '', canRetry: false });
      return;
    }
    const detail = this.session?.transport.detail;
    if (!detail || (older && (!this.current.turnsCursor || this.current.activeScope.conversation_id !== id))) return;
    const abort = new AbortController();
    this.historyRequest = abort;
    this.update({ historyBusy: true });
    try {
      const page = await detail(id, abort.signal, older ? this.current.turnsCursor ?? undefined : undefined);
      if (this.historyRequest !== abort) return;
      const scope = page.conversation.scope;
      const { activeScope } = this.current;
      if (scope.conversation_id !== id || (scope.project_id ?? null) !== (activeScope.project_id ?? null) ||
        (older && !sameScope(scope, activeScope))) throw invalidContract();
      const context = older ? this.current.context : page.turns.at(-1)?.request.context ?? this.current.context;
      if (!this.permitted(context) || (context.project_id ?? null) !== (scope.project_id ?? null)) throw invalidContract();
      const entries = page.turns.filter(({ request, response }) => request.conversation_id === id &&
        contextKey(request.context ?? {}) === contextKey(context) && this.usable(response, scope));
      const combined = new Map([...(older ? this.current.entries : []), ...entries].map(entry => [entry.response.turn_id, entry]));
      const ordered = [...combined.values()].sort((a, b) => a.response.as_of.localeCompare(b.response.as_of));
      this.remember(ordered, scope, context, page.conversation.title);
      this.revision = Math.max(this.revision, scope.revision);
      this.replay = null;
      this.update({ context, activeScope: scope, entries: ordered, acceptedTurnId: ordered.at(-1)?.response.turn_id ?? null,
        ...(!older ? { draft: '' } : {}), turnsCursor: page.next_cursor ?? null, error: null, notice: '', canRetry: false });
    } catch (error) { this.historyError(abort, error); }
    finally { this.finishHistory(abort); }
  }

  async submit(message = this.current.draft, mode = this.current.mode) {
    const { activeScope, context } = this.current;
    if (!this.canSend() || !message.trim()) return;
    const request: TurnRequest = { conversation_id: activeScope.conversation_id, client_turn_id: crypto.randomUUID(),
      mode, message: message.trim(), context: { ...context, revision: activeScope.revision } };
    if (!httpContract('TurnRequest', request)) {
      this.update({ error: new StudioError('invalid', 'Kiểm tra nội dung và ngữ cảnh trước khi gửi.'), canRetry: false });
      return;
    }
    if (message === this.current.draft) this.update({ draft: '' });
    this.replay = request;
    await this.dispatch(request, activeScope);
  }

  async retry() {
    if (this.replay && this.current.canRetry && this.canSend()) await this.dispatch(this.replay, this.current.activeScope);
  }

  private canSend() {
    return Boolean(this.session && !this.session.unavailable && !this.current.historyBusy && !this.attempt &&
      !this.current.revoked && this.permitted(this.current.context));
  }

  private usable(raw: unknown, scope: Scope) {
    const response = parseTurnResponse(raw);
    return response && sameScope(response.scope, scope) && response.provenance === (this.session?.actor.demo ? 'DEMO' : 'VERIFIED');
  }

  private revoke(error: StudioError) {
    if (this.disposed || this.current.revoked) return;
    this.stop();
    this.replay = null;
    this.saved.clear();
    this.update({ error, revoked: true, pending: null, entries: [], acceptedTurnId: null, remoteItems: [], historyCursor: null,
      turnsCursor: null, historyBusy: false, canRetry: false, notice: '' });
  }

  private async dispatch(request: TurnRequest, scope: Scope) {
    const transport = this.session?.transport;
    if (!transport) return;
    this.pendingCancellation = null;
    const attempt: Attempt = { abort: new AbortController(), retired: false };
    this.attempt = attempt;
    this.update({ pending: { request }, error: null, notice: '', canRetry: false });
    const current = () => this.attempt === attempt && sameScope(scope, this.current.activeScope);
    try {
      const response = await transport.send(request, {
        signal: attempt.abort.signal,
        onStart: turnId => {
          attempt.turnId = turnId;
          if (attempt.retired) void this.cancelRemote(attempt);
          if (current()) this.update({ pending: { ...this.current.pending!, turnId } });
        },
        onProgress: stage => { if (current()) this.update({ pending: { ...this.current.pending!, stage } }); },
      });
      if (!current()) return;
      if ((attempt.turnId && response.turn_id !== attempt.turnId) || !this.usable(response, scope)) throw invalidContract();
      if (response.error?.code === 'unauthenticated' || response.error?.code === 'forbidden') {
        this.revoke(new StudioError('unauthorized', 'Phiên Tommy không có quyền truy cập hoặc đã hết hạn.'));
        return;
      }
      const entries = [...this.current.entries.filter(entry => entry.response.turn_id !== response.turn_id), { request, response }];
      this.remember(entries, scope, this.current.context);
      this.replay = null;
      this.update({ entries, acceptedTurnId: response.turn_id });
    } catch (error) {
      if (current()) {
        const safe = error instanceof StudioError ? error : disconnected();
        if (safe.kind === 'unauthorized') this.revoke(safe);
        else this.update({ error: safe, canRetry: safe.retryable });
      }
    } finally {
      if (current()) {
        this.attempt = null;
        this.update({ pending: null });
      }
    }
  }

  private cancelRemote(attempt: Attempt) {
    if (!attempt.turnId) return undefined;
    attempt.cancellation ??= this.session?.transport.cancel(attempt.turnId).then(status =>
      status === 'cancelled' ? 'Đã hủy lượt gửi.' : 'Lượt gửi đã kết thúc. Studio đã bỏ kết quả của lượt này.',
    error => {
      if (error instanceof StudioError && error.kind === 'unauthorized') this.revoke(error);
      return 'Đã dừng chờ phản hồi. Chưa xác nhận được hủy từ Tommy.';
    });
    return attempt.cancellation;
  }

  async cancel() {
    const attempt = this.attempt;
    if (!attempt) return;
    this.pendingCancellation = attempt;
    const result = this.retireAttempt();
    this.replay = null;
    const notice = 'Đã dừng chờ phản hồi. Chưa có xác nhận hủy từ Tommy.';
    this.update({ pending: null, canRetry: false, notice });
    if (result) {
      const message = await result;
      if (this.pendingCancellation === attempt) {
        this.pendingCancellation = null;
        this.update({ notice: message });
      }
    }
  }
}
