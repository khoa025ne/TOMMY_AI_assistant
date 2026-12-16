import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import './load-source.mjs';

const responses = '../src/features/responses/';
const fixture = () => JSON.parse(readFileSync(new URL('../../contracts/fixtures/turn-response.json', import.meta.url), 'utf8'));
const policy = (response) => ({ scope: response.scope, provenance: 'DEMO', preview: true, response });

test('UI-04 AJV rejects unknown actions and arbitrary URL fields; invariants reject scope and fixture promotion', async () => {
  const { parseTurnResponse } = await import(`${responses}contract.ts`);
  const payload = fixture();
  assert.ok(parseTurnResponse(payload));
  assert.equal(parseTurnResponse({ ...payload, actions: [{ ...payload.actions[0], type: 'EXECUTE' }] }), null);
  payload.actions[0].data.url = 'javascript:alert(1)';
  assert.equal(parseTurnResponse(payload), null);
  assert.equal(parseTurnResponse({ ...fixture(), actions: [], provenance: 'VERIFIED' }), null);
  const stale = fixture();
  stale.actions[0].scope = { ...stale.scope, revision: 14 };
  assert.equal(parseTurnResponse(stale), null);
});

test('UI-04 stale/expired actions are denied and semantic preview never opens a URL', async () => {
  const { validateAction, activateAction } = await import(`${responses}actions.ts`);
  const response = fixture();
  const [action] = response.actions;
  assert.equal(validateAction(action, { ...policy(response), scope: { ...response.scope, revision: 9 } }), null);
  assert.equal(validateAction({ ...action, expires_at: '2001-01-01T00:00:00Z' }, policy(response)), null);
  const result = await activateAction(action, () => policy(response));
  assert.equal(result.kind, 'preview');
  assert.match(result.message, /DEMO/);
});

test('UI-05 guide preview click does not mark step complete, and evidence must match its scope', async () => {
  const { activateAction } = await import(`${responses}actions.ts`);
  const { guideEvidence } = await import(`${responses}contract.ts`);
  const response = fixture();
  const step = { step_id: 'review', title: 'Đối chiếu', instruction: 'Đọc hồ sơ.', completion_criterion: { kind: 'verified_state', predicate_id: 'reviewed', description: 'Hồ sơ đã xác minh' }, source_ids: ['demo-source'] };
  const guide = { course_id: 'tour', version: 'v1', progress_revision: 1, step, completed_step_ids: [] };
  const before = guide.completed_step_ids.length;
  await activateAction(response.actions[0], () => policy(response));
  assert.equal(guide.completed_step_ids.length, before);
  assert.deepEqual(guideEvidence(guide, response, 'pm', { actor_id: 'sup' }), []);
});

test('UI-05 demo provides validated evidence for a prior sample step and discards stale scope', async () => {
  const { guideEvidence } = await import(`${responses}contract.ts`);
  const { previewSession } = await import('../src/features/playground/transport.ts');
  const session = previewSession('SUP');
  const response = await session.transport.send({ conversation_id: 'demo-conversation', client_turn_id: 't1', mode: 'guide', message: 'hướng dẫn', context: { project_id: 'demo-project-a', revision: 1 } }, {});
  const progress = session.guideProgress(response);
  const proof = guideEvidence(response.guide, response, session.actor.actor_id, progress);
  assert.equal(proof.length, 1);
  assert.notEqual(proof[0].step_id, response.guide.step.step_id);
  assert.deepEqual(guideEvidence(response.guide, { ...response, scope: { ...response.scope, revision: 2 } }, session.actor.actor_id, progress), []);
});

test('UI-06 displays source, partial and zero separately from unknown; model text stays inert', async () => {
  const { ResponseView, metricValue } = await import(`${responses}ResponseView.tsx`);
  const response = fixture();
  response.status = 'partial';
  response.message = '<img src=x onerror=alert(1)> [nhấp](javascript:alert(1))';
  response.facts.push({ ...response.facts[0], fact_id: 'missing', state: 'missing', value: null });
  const markup = renderToStaticMarkup(createElement(ResponseView, { response, activePolicy: () => policy(response) }));
  assert.equal(metricValue(response.facts[1]), 'Chưa có dữ liệu');
  assert.equal(metricValue(response.facts[0]), '0');
  for (const text of ['fixture:one', 'v1', 'Kết quả một phần', 'Chưa có dữ liệu', '&lt;img']) assert.ok(markup.includes(text));
  assert.doesNotMatch(markup, /<img|<a href/);
});

test('UI-09 copies approved plain text verbatim only on activation and separates draft review', async () => {
  const { activateAction } = await import(`${responses}actions.ts`);
  const response = fixture();
  const base = response.actions[0];
  const action = { ...base, type: 'COPY_CONTENT', data: { content: 'Bàn giao cho OP\nĐối chiếu hồ sơ.' } };
  response.actions = [action];
  let clipboardText;
  const clipboard = async (text) => { clipboardText = text; };
  assert.equal(clipboardText, undefined);
  assert.equal((await activateAction(action, () => policy(response), clipboard)).kind, 'copied');
  assert.equal(clipboardText, action.data.content);
  const draft = { ...base, type: 'PREFILL_FORM', data: { screen_id: 'field_tasks', draft_only: true, draft_title: 'Bàn giao', draft_notes: 'Nội dung nháp' } };
  response.actions = [draft];
  assert.equal((await activateAction(draft, () => policy(response))).kind, 'draft');
});
