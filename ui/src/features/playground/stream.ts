import { parseStreamEvent, parseTurnResponse } from '../responses/contract.js';
import type { SafeError, Stage, TurnResponse } from '../responses/contract.js';
import { disconnected, fromSafeError, invalidContract } from './transportErrors.js';

export type StreamCallbacks = { onStart?: (turnId: string) => void; onProgress?: (stage: Stage) => void };

export async function readTurnStream(body: ReadableStream<Uint8Array>, callbacks: StreamCallbacks): Promise<TurnResponse> {
  const reader = body.getReader();
  const decoder = new TextDecoder('utf-8', { fatal: true });
  const maxFrame = 512 * 1024;
  let buffer = '';
  let eventName = '';
  let data = '';
  let turnId: string | undefined;
  let final: TurnResponse | undefined;
  let failure: SafeError | undefined;
  let done = false;

  function receive(line: string) {
    if (line.startsWith(':')) return;
    if (line) {
      const colon = line.indexOf(':');
      const name = colon < 0 ? line : line.slice(0, colon);
      const value = colon < 0 ? '' : line.slice(colon + 1).replace(/^ /, '');
      if (name === 'event') eventName = value;
      if (name === 'data') data += `${value}\n`;
      if (data.length > maxFrame) throw invalidContract();
      return;
    }
    if (!data) { eventName = ''; return; }
    let payload: unknown;
    try { payload = JSON.parse(data); } catch { throw invalidContract(); }
    const event = parseStreamEvent(payload);
    if (!event || event.event !== eventName || done) throw invalidContract();
    eventName = '';
    data = '';

    if (event.event === 'start' && !turnId) {
      turnId = event.turn_id;
      callbacks.onStart?.(turnId);
    } else if (turnId && event.event === 'done' && (final || failure) && event.turn_id === turnId) {
      done = true;
    } else if (turnId && !final && !failure && event.event === 'progress') {
      callbacks.onProgress?.(event.stage);
    } else if (turnId && !final && !failure && event.event === 'final') {
      const parsed = parseTurnResponse(event.response);
      if (!parsed || parsed.turn_id !== turnId) throw invalidContract();
      final = parsed;
    } else if (turnId && !final && !failure && event.event === 'error') {
      failure = event.error;
    } else {
      throw invalidContract();
    }
  }

  try {
    while (!done) {
      const chunk = await reader.read().catch(() => { throw disconnected(); });
      try { buffer += decoder.decode(chunk.value, { stream: !chunk.done }); } catch { throw invalidContract(); }
      let begin = 0;
      for (let index = 0; index < buffer.length; index++) {
        const char = buffer[index];
        if (char !== '\r' && char !== '\n') continue;
        if (char === '\r' && index === buffer.length - 1 && !chunk.done) break;
        receive(buffer.slice(begin, index));
        if (char === '\r' && buffer[index + 1] === '\n') index++;
        begin = index + 1;
      }
      buffer = buffer.slice(begin);
      if (buffer.length > maxFrame) throw invalidContract();
      if (chunk.done) break;
    }
    if (!done) throw disconnected();
    if (failure) throw fromSafeError(failure);
    if (!final) throw invalidContract();
    return final;
  } finally {
    void reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}
