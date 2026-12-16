import assert from 'node:assert/strict';
import { test } from 'node:test';
import './load-source.mjs';

const playground = '../src/features/playground/';
const state = () => import(`${playground}turnState.ts`);
const transport = () => import(`${playground}transport.ts`);
const stream = () => import(`${playground}stream.ts`);
const prompts = () => import(`${playground}prompts.ts`);

test('UI-01 has exactly two modes and four distinct role/mode sample lists', async () => {
  const { modes, samplesFor } = await prompts();
  assert.deepEqual(modes, ['guide', 'assistant']);
  const sets = modes.flatMap((mode) => ['PM', 'SUP'].map((role) => samplesFor(role, mode)));
  assert.ok(sets.every((samples) => samples.length === 4));
  assert.equal(new Set(sets.map((samples) => samples[0].prompt)).size, 4);
});

test('UI-03 unconfigured transport does not call fetch or use a fixture', async () => {
  const { localApi, previewSession } = await transport();
  let calls = 0;
  const api = localApi(false, 'http://127.0.0.1:5178', async () => { calls++; });
  assert.equal(calls, 0);
  assert.equal(api.provenance, undefined);
  assert.equal((await api.connect()).kind, 'unconfigured');
  assert.equal(calls, 0);
  assert.equal(previewSession('PM').actor.demo, true);
});

test('UI-02 revokes old output and scopes conversation history when project changes', async () => {
  const { StudioController } = await state();
  const { previewSession } = await transport();
  const controller = new StudioController(previewSession('PM'));
  controller.edit('xem tiến độ');
  await controller.submit();
  assert.equal(controller.snapshot().entries.length, 1);
  assert.equal(controller.history().length, 1);
  controller.changeContext({ project_id: 'demo-project-b' });
  assert.equal(controller.snapshot().activeScope.project_id, 'demo-project-b');
  assert.equal(controller.snapshot().entries.length, 0);
  assert.equal(controller.history().length, 0);
  controller.changeContext({ project_id: 'demo-project-a' });
  await controller.resume(controller.history()[0].id);
  assert.equal(controller.snapshot().entries.length, 1);
});

test('UI-07 deduplicates submit, cancels by server id, and discards a held final', async () => {
  const { StudioController } = await state();
  const { previewSession } = await transport();
  const preview = previewSession('PM');
  let release;
  let cancelled;
  let submissions = 0;
  const controller = new StudioController({ ...preview, transport: {
    ...preview.transport,
    async send(request, options) {
      submissions++;
      const response = await preview.transport.send(request, options);
      return new Promise((resolve) => { release = () => resolve(response); });
    },
    async cancel(id) { cancelled = id; return 'cancelled'; },
  } });
  controller.edit('xem công việc');
  const first = controller.submit();
  await controller.submit();
  await controller.cancel();
  release();
  await first;
  assert.equal(submissions, 1);
  assert.ok(cancelled);
  assert.equal(controller.snapshot().acceptedTurnId, null);
  assert.equal(controller.snapshot().entries.length, 0);
});

test('UI-07 switching scope invalidates a response even if the transport ignores abort', async () => {
  const { StudioController } = await state();
  const { previewSession } = await transport();
  const preview = previewSession('SUP');
  let release;
  const controller = new StudioController({ ...preview, transport: {
    ...preview.transport,
    async send(request, options) {
      const reply = await preview.transport.send(request, options);
      return new Promise((resolve) => { release = () => resolve(reply); });
    },
  } });
  controller.edit('bàn giao');
  const pending = controller.submit();
  await Promise.resolve();
  controller.changeContext({ project_id: 'demo-project-b' });
  release();
  await pending;
  assert.equal(controller.snapshot().acceptedTurnId, null);
  assert.deepEqual(controller.snapshot().entries, []);
});

test('UI-11 retries the exact request while retaining a newer draft and the last valid result', async () => {
  const { StudioController } = await state();
  const { previewSession, StudioError } = await transport();
  const preview = previewSession('PM');
  const sent = [];
  const controller = new StudioController({ ...preview, transport: { ...preview.transport, send(request, options) {
    sent.push(request);
    if (sent.length === 2) throw new StudioError('offline', 'Mất kết nối', true);
    return preview.transport.send(request, options);
  } } });
  controller.edit('trước đó');
  await controller.submit();
  controller.edit('vui lòng thử lại');
  await controller.submit();
  assert.equal(controller.snapshot().entries.length, 1);
  controller.edit('bản nháp mới');
  controller.setMode('guide');
  await controller.retry();
  assert.deepEqual(sent[1], sent[2]);
  assert.equal(controller.snapshot().draft, 'bản nháp mới');
  assert.equal(controller.snapshot().entries.length, 2);
});

test('UI-02 and UI-11 a revoked session stays locked across new conversations and projects', async () => {
  const { StudioController } = await state();
  const { previewSession, StudioError } = await transport();
  const preview = previewSession('PM');
  let calls = 0;
  const controller = new StudioController({ ...preview, transport: { ...preview.transport,
    async send(request, options) {
      if (++calls === 1) return preview.transport.send(request, options);
      throw new StudioError('unauthorized', 'Phiên đã bị thu hồi');
    },
    async list() { calls++; throw Error('Unexpected history request'); },
  } });
  await controller.submit('kết quả cũ');
  await controller.submit('kiểm tra quyền');
  controller.newConversation();
  controller.changeContext({ project_id: 'demo-project-b' });
  await controller.loadHistory();
  await controller.submit('không gửi với phiên đã bị thu hồi');
  assert.equal(calls, 2);
  assert.equal(controller.snapshot().error?.kind, 'unauthorized');
  assert.deepEqual(controller.snapshot().entries, []);
  assert.deepEqual(controller.history(), []);
});

test('UI-07 a rejected cancel authorization clears prior results and locks the session', async () => {
  const { StudioController } = await state();
  const { previewSession, StudioError } = await transport();
  const preview = previewSession('PM');
  let held = false;
  const controller = new StudioController({ ...preview, transport: { ...preview.transport,
    async send(request, options) {
      if (!held) return preview.transport.send(request, options);
      options.onStart('held-turn');
      return new Promise(resolve => options.signal.addEventListener('abort', () => resolve(null), { once: true }));
    },
    async cancel() { throw new StudioError('unauthorized', 'Phiên đã bị thu hồi'); },
  } });
  await controller.submit('kết quả cũ');
  held = true;
  const pending = controller.submit('lượt cần hủy');
  await controller.cancel();
  await pending;
  assert.equal(controller.snapshot().error?.kind, 'unauthorized');
  assert.deepEqual(controller.snapshot().entries, []);
  assert.deepEqual(controller.history(), []);
});

test('UI-07 an earlier cancellation acknowledgement cannot replace the current cancellation notice', async () => {
  const { StudioController } = await state();
  const { previewSession } = await transport();
  const preview = previewSession('SUP');
  const releases = [];
  const controller = new StudioController({ ...preview, transport: { ...preview.transport,
    async send(request, options) {
      options.onStart(request.client_turn_id);
      return new Promise(resolve => options.signal.addEventListener('abort', () => resolve(null), { once: true }));
    },
    cancel() { return new Promise(resolve => releases.push(resolve)); },
  } });
  const first = controller.submit('lượt đầu');
  const cancelFirst = controller.cancel();
  const second = controller.submit('lượt sau');
  const cancelSecond = controller.cancel();
  releases[0]('cancelled');
  await cancelFirst;
  assert.match(controller.snapshot().notice, /Chưa có xác nhận/);
  releases[1]('already_final');
  await Promise.all([first, second, cancelSecond]);
  assert.match(controller.snapshot().notice, /đã kết thúc/);
});

test('UI-02 older history pages preserve the active entity and reject a new scope revision', async () => {
  const { StudioController } = await state();
  const { previewSession } = await transport();
  const preview = previewSession('PM');
  const scope = { project_id: 'demo-project-a', conversation_id: 'conversation-a', revision: 4 };
  const context = { ...preview.initialContext, entity_type: 'survey', entity_id: 'survey-a', revision: scope.revision };
  const currentRequest = { conversation_id: scope.conversation_id, context, client_turn_id: 'current', message: 'hiện tại', mode: 'assistant' };
  const entry = async (request) => ({ request, response: await preview.transport.send(request, {}) });
  const current = await entry(currentRequest);
  const prior = await entry({ ...currentRequest, client_turn_id: 'prior', context: { ...context, entity_id: 'survey-b' } });
  const summary = { scope, title: 'Khảo sát', updated_at: current.response.as_of };
  let page = { conversation: summary, turns: [current], next_cursor: 'older' };
  const controller = new StudioController({ ...preview, preview: false, transport: { ...preview.transport,
    async list() { return { items: [summary] }; },
    async detail() { return page; },
  } });
  await controller.loadHistory();
  await controller.resume(scope.conversation_id);
  page = { ...page, turns: [prior] };
  await controller.resume(scope.conversation_id, true);
  assert.equal(controller.snapshot().context.entity_id, 'survey-a');
  assert.deepEqual(controller.snapshot().entries, [current]);
  page = { ...page, conversation: { ...summary, scope: { ...scope, revision: 5 } } };
  await controller.resume(scope.conversation_id, true);
  assert.deepEqual(controller.snapshot().activeScope, scope);
  assert.deepEqual(controller.snapshot().entries, [current]);
});

test('UI-07 SSE handles split UTF-8, CRLF/comments and validates the terminal sequence', async () => {
  const { readTurnStream } = await stream();
  const { previewSession } = await transport();
  const session = previewSession('PM');
  const response = await session.transport.send({ conversation_id: 'demo-conversation', client_turn_id: 'demo-turn', mode: 'assistant', message: 'Tiến độ', context: { project_id: 'demo-project-a', revision: 1 } }, {});
  const frame = (value) => `event: ${value.event}\r\ndata: ${JSON.stringify(value)}\r\n\r\n`;
  const intro = ': heartbeat\r\n\r\n' + frame({ event: 'start', turn_id: response.turn_id });
  const final = frame({ event: 'final', response });
  const done = frame({ event: 'done', turn_id: response.turn_id });
  const body = (text) => new ReadableStream({ start(controller) {
    const bytes = new TextEncoder().encode(text);
    for (let i = 0; i < bytes.length; i += 13) controller.enqueue(bytes.slice(i, i + 13));
    controller.close();
  } });
  assert.deepEqual(await readTurnStream(body(intro + final + done), {}), response);
  await assert.rejects(() => readTurnStream(body(intro + final), {}), { kind: 'offline' });
  await assert.rejects(() => readTurnStream(body(intro + done), {}), { kind: 'invalid' });
});

test('UI-03 and UI-07 HTTP adapter uses explicit server demo auth, capability fallback and bodyless cancellation', async () => {
  const { localApi, previewSession } = await transport();
  const fixture = previewSession('SUP');
  const calls = [];
  const capability = (capability_id, available) => ({ capability_id, configured: available, verified: false, available,
    provenance: 'DEMO', reason: 'fixture' });
  const token = 'synthetic-local-token-only-for-test-000';
  const api = localApi(true, 'http://127.0.0.1:5178', async (url, options) => {
    calls.push({ url, options });
    if (url.endsWith('/capabilities')) return Response.json({ items: [capability('turn', true), capability('stream', false)] });
    if (url.endsWith('/demo/session')) return Response.json({ actor: fixture.actor, session_token: token, expires_at: '2099-01-01T00:00:00Z' }, { status: 201 });
    if (url.endsWith('/turns')) return Response.json(await fixture.transport.send(JSON.parse(options.body), {}));
    if (url.endsWith('/cancel')) return Response.json({ turn_id: 'turn-1', status: 'already_final' });
    throw new Error('Unexpected mock route');
  });
  const session = await api.demo('SUP', new AbortController().signal);
  assert.equal(session.preview, false);
  const response = await session.transport.send({ conversation_id: 'c1', client_turn_id: 'turn-1', mode: 'assistant', message: 'tóm tắt', context: { project_id: 'demo-project-a', revision: 1 } }, {});
  assert.equal(response.status, 'partial');
  assert.equal(await session.transport.cancel(response.turn_id), 'already_final');
  assert.deepEqual(calls.map(({ url }) => new URL(url).pathname), ['/v1/capabilities', '/v1/demo/session', '/v1/turns', '/v1/turns/turn-1/cancel']);
  assert.equal(calls[1].options.headers.has('Authorization'), false);
  assert.equal(calls[2].options.headers.get('Authorization'), `Bearer ${token}`);
  assert.equal(calls[3].options.method, 'POST');
  assert.equal(calls[3].options.body, undefined);
});
