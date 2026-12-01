import test from 'node:test';
import assert from 'node:assert/strict';
import { consumeSSE, validateResult, search, safeUrl } from '../web_v3/js/api.js';
import { sampleResult } from '../web_v3/js/sample.js';

test('SSE preserves UTF-8, CRLF and multiline JSON across byte fragments', async () => {
  const bytes = new TextEncoder().encode('event: progress\r\ndata: {"message":\r\ndata: "正在回溯原帖"}\r\n\r\nevent: complete\ndata: {"posts":[]}');
  const stream = new ReadableStream({ start(controller) { for (const byte of bytes) controller.enqueue(Uint8Array.of(byte)); controller.close(); } });
  const events = [];
  await consumeSSE(stream, (type, data) => events.push({ type, data }));
  assert.deepEqual(events, [{ type: 'progress', data: { message: '正在回溯原帖' } }, { type: 'complete', data: { posts: [] } }]);
});

test('invalid citations and altered quotations are omitted, raw original stays exact', () => {
  const result = structuredClone(sampleResult);
  const original = result.posts[0].events[0].questions[0].text;
  result.claims.push({ text: '没有出处', citations: [] });
  result.claims.push({ text: '不存在', citations: [{ postId: result.posts[0].id, qid: 'missing' }] });
  result.claims.push({ text: '“修改过的原文”', citations: result.claims[0].citations });
  const valid = validateResult(result);
  assert.equal(valid.claims.length, 1);
  assert.equal(valid.omittedClaims, 3);
  assert.equal(valid.posts[0].events[0].questions[0].text, original);
});

test('repeated printed question numbers are allowed with distinct qids', () => {
  const result = structuredClone(sampleResult);
  result.posts[0].events[0].questions[1].no = '3';
  assert.equal(validateResult(result).posts[0].events[0].questions.length, 2);
  result.posts[0].events[0].questions[1].qid = 'A-1-3';
  assert.throws(() => validateResult(result));
});

test('demo cancellation aborts before a result is emitted', async () => {
  const controller = new AbortController();
  const promise = search('Kimi', '6m', { signal: controller.signal, config: { mode: 'demo' }, onProgress() { controller.abort(); } });
  await assert.rejects(promise, { name: 'AbortError' });
});

test('source links exclude script and data URLs', () => {
  assert.equal(safeUrl('javascript:alert(1)'), null);
  assert.equal(safeUrl('data:text/html,bad'), null);
  assert.ok(safeUrl(sampleResult.posts[0].sourceUrl));
});
