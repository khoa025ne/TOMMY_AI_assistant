import { httpContract, parseTurnResponse } from '../responses/contract.js';
import type { Actor, CancelStatus, Capability, ContextInput, ConversationDetail, ConversationPage, Role, TurnRequest, TurnResponse } from '../responses/contract.js';
import { demoProjects, demonstration, demonstrationEvidence } from './demo.js';
import { readTurnStream } from './stream.js';
import type { StreamCallbacks } from './stream.js';
import { disconnected, fromSafeError, invalidContract, StudioError } from './transportErrors.js';

export { StudioError } from './transportErrors.js';
type SendOptions = StreamCallbacks & { signal?: AbortSignal };
export type TurnTransport = {
  send: (request: TurnRequest, options: SendOptions) => Promise<TurnResponse>;
  cancel: (turnId: string) => Promise<CancelStatus>;
  list?: (signal: AbortSignal, cursor?: string) => Promise<ConversationPage>;
  detail?: (id: string, signal: AbortSignal, cursor?: string) => Promise<ConversationDetail>;
};
export type StudioSession = { actor: Actor; transport: TurnTransport; initialContext: ContextInput; preview: boolean; unavailable?: string;
  guideProgress?: (response: TurnResponse) => unknown;
};

const loopbackUiOrigins = ['http://127.0.0.1:5178', 'http://127.0.0.1:8010'];
const endpoint = 'http://127.0.0.1:8010';
type ApiState = { kind: 'unconfigured' | 'offline'; message: string } | { kind: 'available'; items: Capability[] };

export function previewSession(role: Role): StudioSession {
  const actor = { actor_id: `demo-${role.toLowerCase()}`, display_name: role === 'PM' ? 'Minh An' : 'Thanh Hà', role,
    permitted_project_ids: demoProjects.map(project => project.id), session_id: crypto.randomUUID(), demo: true };
  return {
    actor, preview: true, initialContext: { project_id: demoProjects[0].id, screen_id: 'overview' },
    guideProgress: response => demonstrationEvidence(response, actor.actor_id),
    transport: {
      async send(request, options) {
        const id = request.client_turn_id;
        options.onStart?.(id);
        options.onProgress?.('validation');
        return demonstration(request, id);
      },
      async cancel() { return 'cancelled'; },
    },
  };
}

function ready(items: Capability[], id: string, demo: boolean) {
  const matches = items.filter(item => item.capability_id === id);
  return matches.length === 1 && matches[0].available && matches[0].configured &&
    (demo ? matches[0].provenance === 'DEMO' : matches[0].verified && matches[0].provenance === 'VERIFIED');
}

export function localApi(enabled: boolean, origin: string, fetcher: typeof fetch = fetch) {
  const configured = enabled && loopbackUiOrigins.includes(origin);

  async function request(path: string, options: { data?: object; method?: 'POST'; signal?: AbortSignal; token?: string; stream?: boolean } = {}) {
    if (!configured) throw new StudioError('unconfigured', 'API Tommy cục bộ chưa được cấu hình.');
    const headers = new Headers({ Accept: options.stream ? 'text/event-stream' : 'application/json' });
    if (options.data) headers.set('Content-Type', 'application/json');
    if (options.token) headers.set('Authorization', `Bearer ${options.token}`);
    let response: Response;
    try {
      response = await fetcher(`${endpoint}${path}`, {
        method: options.method ?? (options.data ? 'POST' : 'GET'), body: options.data ? JSON.stringify(options.data) : undefined,
        signal: options.signal, headers, credentials: 'omit', redirect: 'error', cache: 'no-store',
      });
    } catch { throw disconnected(); }
    if (response.ok) return response;
    const error = httpContract('ErrorEnvelope', await response.json().catch(() => null));
    if (error) throw fromSafeError(error.error, response.status);
    if (response.status === 401 || response.status === 403) {
      throw new StudioError('unauthorized', 'Phiên Tommy không có quyền truy cập hoặc đã hết hạn.');
    }
    throw invalidContract();
  }

  async function json(path: string, options?: Parameters<typeof request>[1]): Promise<unknown> {
    const response = await request(path, options);
    try { return await response.json(); } catch { throw invalidContract(); }
  }

  async function capabilities(signal?: AbortSignal) {
    const parsed = httpContract('Capabilities', await json('/v1/capabilities', { signal }));
    if (!parsed || new Set(parsed.items.map(item => item.capability_id)).size !== parsed.items.length) throw invalidContract();
    return parsed.items;
  }

  function serverSession(actor: Actor, token: string, expiresAt: string, items: Capability[]): StudioSession {
    const actorVerified = httpContract('DemoSessionResponse', { actor, session_token: token, expires_at: expiresAt });
    if (!actorVerified || !Number.isFinite(Date.parse(expiresAt)) || Date.parse(expiresAt) <= Date.now()) throw invalidContract();
    const turn = items.find(item => item.capability_id === 'turn');
    const allowed = ready(items, 'turn', actor.demo);
    const unavailable = allowed ? undefined : `Tommy chưa mở lượt gửi (${turn?.reason ?? 'unconfigured'}).`;
    const useStream = ready(items, 'stream', actor.demo);
    function auth(signal?: AbortSignal) {
      if (Date.parse(expiresAt) <= Date.now()) throw new StudioError('unauthorized', 'Phiên Tommy đã hết hạn.');
      if (unavailable) throw new StudioError('unconfigured', unavailable);
      return { token, signal };
    }
    return {
      actor, preview: false, unavailable, initialContext: { project_id: actor.permitted_project_ids[0] ?? null },
      transport: {
        async send(data, options) {
          if (!httpContract('TurnRequest', data)) throw invalidContract();
          if (useStream) {
            const response = await request('/v1/turns/stream', { ...auth(options.signal), data, stream: true });
            const mediaType = response.headers.get('Content-Type')?.split(';')[0].trim().toLowerCase();
            if (mediaType !== 'text/event-stream' || !response.body) throw invalidContract();
            return readTurnStream(response.body, options);
          }
          const parsed = parseTurnResponse(await json('/v1/turns', { ...auth(options.signal), data }));
          if (!parsed) throw invalidContract();
          return parsed;
        },
        async cancel(id) {
          const parsed = httpContract('CancelResult', await json(`/v1/turns/${encodeURIComponent(id)}/cancel`, { ...auth(), method: 'POST' }));
          if (!parsed || parsed.turn_id !== id) throw invalidContract();
          return parsed.status;
        },
        async list(signal, cursor) {
          const query = new URLSearchParams({ limit: '20' });
          if (cursor) query.set('cursor', cursor);
          const parsed = httpContract('ConversationPage', await json(`/v1/conversations?${query}`, auth(signal)));
          if (!parsed) throw invalidContract();
          return parsed;
        },
        async detail(id, signal, cursor) {
          const query = new URLSearchParams({ limit: '100' });
          if (cursor) query.set('cursor', cursor);
          const parsed = httpContract('ConversationDetail', await json(`/v1/conversations/${encodeURIComponent(id)}?${query}`, auth(signal)));
          if (!parsed || parsed.conversation.scope.conversation_id !== id) throw invalidContract();
          return parsed;
        },
      },
    };
  }

  return {
    configured,
    async connect(signal?: AbortSignal): Promise<ApiState> {
      if (!configured) return { kind: 'unconfigured', message: 'API Tommy cục bộ chưa được cấu hình.' };
      try { return { kind: 'available', items: await capabilities(signal) }; }
      catch (error) { return { kind: 'offline', message: error instanceof StudioError ? error.message : disconnected().message }; }
    },
    async demo(role: Role, signal: AbortSignal) {
      const items = await capabilities(signal);
      const parsed = httpContract('DemoSessionResponse', await json('/v1/demo/session', { data: { preset: role.toLowerCase() }, signal }));
      if (!parsed || !parsed.actor.demo || parsed.actor.role !== role || parsed.actor.developer) throw invalidContract();
      return serverSession(parsed.actor, parsed.session_token, parsed.expires_at, items);
    },
  };
}
