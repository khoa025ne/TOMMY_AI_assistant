import assert from 'node:assert/strict';
import { performance } from 'node:perf_hooks';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import './load-source.mjs';

const [{ StudioController }, { previewSession }, { ResponseView }] = await Promise.all([
  import('../src/features/playground/turnState.ts'),
  import('../src/features/playground/transport.ts'),
  import('../src/features/responses/ResponseView.tsx'),
]);

const session = previewSession('PM');
const controller = new StudioController(session);
const draftUpdates = [];
for (let index = 0; index < 100; index++) {
  const start = performance.now();
  controller.edit(`Tóm tắt hồ sơ thử nghiệm ${index + 1}`);
  draftUpdates.push(performance.now() - start);
  await controller.submit(controller.snapshot().draft, 'assistant');
}

const { entries } = controller.snapshot();
assert.equal(entries.length, 100);
const conversation = createElement('ol', {}, entries.map(entry => createElement('li', { key: entry.response.turn_id },
  createElement('p', {}, entry.request.message),
  createElement(ResponseView, { response: entry.response, activePolicy: () => ({ scope: entry.response.scope,
    provenance: 'DEMO', preview: true, response: entry.response }) }),
)));
assert.match(renderToStaticMarkup(conversation), /Tóm tắt hồ sơ thử nghiệm 100/);

const renders = Array.from({ length: 20 }, () => {
  const start = performance.now();
  renderToStaticMarkup(conversation);
  return performance.now() - start;
});

function percentiles(samples) {
  const sorted = [...samples].sort((a, b) => a - b);
  return { samples: samples.length, p50Ms: +sorted[Math.ceil(sorted.length * .5) - 1].toFixed(3),
    p95Ms: +sorted[Math.ceil(sorted.length * .95) - 1].toFixed(3) };
}

console.log(JSON.stringify({ environment: `Node ${process.version}, local fixtures`, turns: entries.length,
  stateDraftUpdateOnly: percentiles(draftUpdates), reactStaticMarkupOnly: percentiles(renders) }, null, 2));
