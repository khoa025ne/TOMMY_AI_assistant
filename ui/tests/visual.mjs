import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';

const executable = process.argv[2] ?? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
const origin = 'http://127.0.0.1:5178';
assert.ok(existsSync(executable), 'Cần đường dẫn trình duyệt Chromium cục bộ.');

const profile = mkdtempSync(join(tmpdir(), 'tommy-05-visual-'));
const browser = spawn(executable, [
  '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
  '--disable-background-networking', '--disable-component-update', '--disable-sync',
  '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', '--remote-debugging-pipe',
  `--user-data-dir=${profile}`, 'about:blank',
], { windowsHide: true, stdio: ['ignore', 'ignore', 'pipe', 'pipe', 'pipe'] });

const pending = new Map();
let nextId = 0;
let pipe = '';
let sessionId;
let diagnostics = '';
browser.stderr.setEncoding('utf8');
browser.stderr.on('data', chunk => { diagnostics = (diagnostics + chunk).slice(-6000); });
browser.stdio[4].setEncoding('utf8');
browser.stdio[4].on('data', chunk => {
  pipe += chunk;
  let end;
  while ((end = pipe.indexOf('\0')) !== -1) {
    const { id, result, error } = JSON.parse(pipe.slice(0, end));
    pipe = pipe.slice(end + 1);
    const operation = pending.get(id);
    if (!operation) continue;
    pending.delete(id);
    clearTimeout(operation.timeout);
    if (error) operation.reject(new Error(error.message));
    else operation.resolve(result);
  }
});

async function cdp(method, params = {}, session = sessionId) {
  const id = ++nextId;
  return new Promise((resolve, reject) => {
    const timeout = setTimeout(() => {
      pending.delete(id);
      reject(new Error(`Chromium timeout: ${method}`));
    }, 20_000);
    pending.set(id, { resolve, reject, timeout });
    browser.stdio[3].write(`${JSON.stringify({ id, method, params, ...(session ? { sessionId: session } : {}) })}\0`, error => {
      if (!error) return;
      pending.delete(id);
      clearTimeout(timeout);
      reject(error);
    });
  });
}

const evaluate = async (expression, awaitPromise = false) => {
  const data = await cdp('Runtime.evaluate', { expression, returnByValue: true, awaitPromise, userGesture: true });
  if (data.exceptionDetails) throw new Error(data.exceptionDetails.exception?.description ?? data.exceptionDetails.text);
  return data.result.value;
};
const quote = text => JSON.stringify(text);
const dom = selector => `document.querySelector(${quote(selector)})`;

async function waitFor(expression) {
  for (let index = 0; index < 80; index++) {
    if (await evaluate(expression)) return;
    await delay(75);
  }
  throw new Error(`Điều kiện giao diện chưa xuất hiện: ${expression}`);
}

async function go(path, ready) {
  await cdp('Page.navigate', { url: `${origin}${path}` });
  await waitFor(`location.pathname + location.search === ${quote(path)} && !!${dom(ready)}`);
}

const click = selector => evaluate(`${dom(selector)}.click()`);
const focus = selector => evaluate(`${dom(selector)}.focus()`);
const select = (selector, value) => evaluate(`(() => { const control = ${dom(selector)}; control.value = ${quote(value)}; control.dispatchEvent(new Event('change', { bubbles: true })); })()`);
const textCount = selector => evaluate(`document.querySelectorAll(${quote(selector)}).length`);

async function key(name, code, virtual, modifiers = 0) {
  const options = { key: name, code, windowsVirtualKeyCode: virtual, modifiers };
  await cdp('Input.dispatchKeyEvent', { ...options, type: 'keyDown', ...(name === 'Enter' ? { text: '\r' } : {}) });
  await cdp('Input.dispatchKeyEvent', { ...options, type: 'keyUp' });
}

async function viewport(width, height) {
  await cdp('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: width < 768 });
}

async function screenshot(name) {
  if (!process.argv.includes('--evidence')) return;
  const { data } = await cdp('Page.captureScreenshot', { format: 'png', fromSurface: true });
  writeFileSync(new URL(`../../docs/handoffs/05-${name}.png`, import.meta.url), Buffer.from(data, 'base64'));
}

async function overflow() {
  const measurements = await evaluate(`({ width: innerWidth, document: document.documentElement.scrollWidth,
    thread: document.querySelector('.conversation-scroll')?.scrollWidth,
    contentWidth: document.querySelector('.conversation-scroll')?.clientWidth,
    controls: [...document.querySelectorAll('button, select, textarea')].filter(e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden')
      .map(e => e.getBoundingClientRect()).every(rect => rect.left >= -1 && rect.right <= innerWidth + 1) })`);
  assert.equal(measurements.document, measurements.width, JSON.stringify(measurements));
  if (measurements.thread != null) assert.equal(measurements.thread, measurements.contentWidth, JSON.stringify(measurements));
  assert.ok(measurements.controls, JSON.stringify(measurements));
}

const stats = values => {
  const sorted = [...values].sort((a, b) => a - b);
  return { samples: sorted.length, p50: +sorted[Math.floor((sorted.length - 1) * 0.5)].toFixed(2),
    p95: +sorted[Math.ceil(sorted.length * 0.95) - 1].toFixed(2), max: +sorted.at(-1).toFixed(2) };
};

try {
  const version = await cdp('Browser.getVersion');
  const { targetId } = await cdp('Target.createTarget', { url: 'about:blank' });
  ({ sessionId } = await cdp('Target.attachToTarget', { targetId, flatten: true }));
  await cdp('Page.enable');
  await viewport(1440, 900);
  await cdp('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }, { name: 'prefers-reduced-motion', value: 'reduce' }] });
  await go('/', '#chat-input');
  assert.equal(await evaluate(`document.querySelector('button[type=submit]').disabled`), true);
  assert.equal(await evaluate(`performance.getEntriesByType('resource').filter(e => e.name.includes(':8010')).length`), 0);
  await key('Tab', 'Tab', 9);
  assert.equal(await evaluate('document.activeElement.className'), 'skip-link');
  await key('Enter', 'Enter', 13);
  assert.equal(await evaluate('document.activeElement.id'), 'main-content');
  await screenshot('playground-disconnected');

  await focus('.welcome-action');
  await key('Enter', 'Enter', 13);
  await waitFor('!!document.querySelector(".session-dialog[open]")');
  await key('Escape', 'Escape', 27);
  await waitFor('!document.querySelector(".session-dialog[open]")');
  assert.ok(await evaluate(`document.activeElement.matches('.welcome-action')`));
  await focus('.welcome-action');
  await key('Enter', 'Enter', 13);
  await focus('.session-dialog .primary');
  await key('Enter', 'Enter', 13);
  await waitFor('document.querySelector(".welcome h2")?.textContent.includes("Minh An")');

  await focus('.prompt-chip');
  await key('Enter', 'Enter', 13);
  assert.equal(await evaluate('document.activeElement.id'), 'chat-input');
  await key('Enter', 'Enter', 13, 8);
  assert.match(await evaluate(`${dom('#chat-input')}.value`), /\n/);
  assert.equal(await textCount('.turn-entry'), 0);
  await key('Enter', 'Enter', 13);
  await waitFor('!!document.querySelector(".guide-panel")');
  await key('Enter', 'Enter', 13);
  assert.equal(await textCount('.turn-entry'), 1);
  const progress = await evaluate(`${dom('.state-label')}.textContent`);
  await click('.guide-panel .action-control button');
  await waitFor(`${dom('.action-control [role=status]')}.textContent.includes('Xem thử DEMO')`);
  assert.equal(await evaluate(`${dom('.state-label')}.textContent`), progress);
  await click('.sources summary');
  await screenshot('guide-desktop');

  await select('#context-project', 'demo-project-b');
  assert.equal(await textCount('.turn-entry'), 0);
  assert.equal(await textCount('.studio-sidebar .history li'), 0);
  await select('#context-project', 'demo-project-a');
  await click('.studio-sidebar .history li button');
  await waitFor('!!document.querySelector(".guide-panel")');

  await click('.studio-sidebar .rail-new');
  await click('.mode-toggle button:nth-child(2)');
  await click('.prompt-chip:last-child');
  await key('Enter', 'Enter', 13);
  await waitFor('document.querySelectorAll(".action-control button").length === 2');
  await focus('.action-control button');
  await key('Enter', 'Enter', 13);
  await waitFor('!!document.querySelector(".draft-dialog[open]")');
  await key('Escape', 'Escape', 27);
  await waitFor('!document.querySelector(".draft-dialog[open]")');
  assert.ok(await evaluate(`document.activeElement.matches('.action-control button')`));
  assert.equal(await textCount('.turn-entry'), 1);
  await cdp('Browser.grantPermissions', { origin, permissions: ['clipboardReadWrite', 'clipboardSanitizedWrite'] }, null);
  await click('.action-control:last-child button');
  await waitFor('document.querySelector(".action-control:last-child [role=status]")?.textContent === "Đã sao chép văn bản."');
  assert.match(await evaluate('navigator.clipboard.readText()', true), /^Bàn giao thử nghiệm/);

  await click('.context-session button');
  await select('#demo-role', 'SUP');
  await click('.session-dialog .primary');
  await waitFor('document.querySelector(".welcome h2")?.textContent.includes("Thanh Hà")');
  await click('.mode-toggle button:nth-child(2)');
  for (const [width, height] of [[320, 720], [375, 812], [768, 900], [1024, 900], [1440, 900]]) {
    await viewport(width, height);
    await delay(70);
    await overflow();
    if (width === 375) {
      await click('.theme-control');
      assert.equal(await evaluate('document.documentElement.dataset.theme'), 'dark');
      assert.ok(await evaluate('matchMedia("(prefers-reduced-motion: reduce)").matches'));
      await screenshot('assistant-mobile-dark');
      await click('.mobile-nav-trigger');
      assert.equal(await textCount('.mobile-menu[open]'), 1);
      await key('Escape', 'Escape', 27);
      await waitFor('!document.querySelector(".mobile-menu[open]")');
    }
  }

  const measurements = await evaluate(`(async () => {
    const input = document.querySelector('#chat-input');
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
    const frame = () => new Promise(requestAnimationFrame);
    const type = value => { setter.call(input, value); input.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText' })); };
    const output = [];
    const inputTimes = [];
    for (let index = 1; index <= 100; index++) {
      const start = performance.now();
      type('Tóm tắt tiến độ thử nghiệm ' + index);
      await frame();
      if (index >= 81) inputTimes.push(performance.now() - start);
      const submitted = performance.now();
      input.form.requestSubmit();
      for (let tick = 0; document.querySelectorAll('.turn-entry').length !== index && tick < 30; tick++) await frame();
      if (document.querySelectorAll('.turn-entry').length !== index) throw new Error('Thiếu lượt ' + index);
      await frame();
      if (index >= 81) output.push(performance.now() - submitted);
    }
    return { inputTimes, output, entries: document.querySelectorAll('.turn-entry').length };
  })()`, true);
  assert.equal(measurements.entries, 100);
  await overflow();
  await go('/lab', '.lab-view');
  assert.equal(await textCount('.lab-filters'), 0);
  await go('/lab?preview=1', '.lab-filters');
  for (const [width, height] of [[320, 720], [375, 812], [768, 900], [1024, 900], [1440, 900]]) {
    await viewport(width, height);
    await delay(70);
    await overflow();
  }
  await screenshot('lab-desktop-dark');
  console.log(JSON.stringify({ browser: version.product, viewports: [320, 375, 768, 1024, 1440],
    verified: ['keyboard', 'dialog focus', 'clipboard', 'scope isolation', 'no normal fixture', 'light/dark', 'reduced motion', 'Lab gate'],
    benchmark: { entries: measurements.entries, inputNextFrameMs: stats(measurements.inputTimes), renderNextFrameMs: stats(measurements.output) }, screenshots: process.argv.includes('--evidence') }, null, 2));
} catch (error) {
  if (diagnostics) console.error(diagnostics);
  throw error;
} finally {
  if (browser.exitCode === null) {
    await cdp('Browser.close', {}, null).catch(() => undefined);
    if (browser.exitCode === null) browser.kill();
  }
}
