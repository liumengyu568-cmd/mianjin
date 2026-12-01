import { sampleResult } from './sample.js';

export function safeUrl(value) {
  if (!value) return null;
  try { const url = new URL(value); return ['http:', 'https:'].includes(url.protocol) ? url.href : null; }
  catch { return null; }
}

export function delay(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(new DOMException('Aborted', 'AbortError'));
    const abort = () => { clearTimeout(timer); reject(new DOMException('Aborted', 'AbortError')); };
    const timer = setTimeout(() => { signal?.removeEventListener('abort', abort); resolve(); }, ms);
    signal?.addEventListener('abort', abort, { once: true });
  });
}

// Handles arbitrarily fragmented UTF-8, CRLF, multiline data and final frames.
export async function consumeSSE(stream, onEvent) {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let pending = '';
  let eventName = 'message';
  let data = [];
  const dispatch = () => {
    if (data.length) {
      let payload;
      try { payload = JSON.parse(data.join('\n')); }
      catch { throw new Error('搜索服务返回了无法读取的事件，请重试。'); }
      onEvent(eventName, payload);
    }
    eventName = 'message'; data = [];
  };
  const line = value => {
    const clean = value.endsWith('\r') ? value.slice(0, -1) : value;
    if (!clean) return dispatch();
    if (clean.startsWith('event:')) eventName = clean.slice(6).trim();
    if (clean.startsWith('data:')) data.push(clean.slice(5).replace(/^ /, ''));
  };
  try {
    while (true) {
      const { done, value } = await reader.read();
      pending += decoder.decode(value, { stream: !done });
      let end;
      while ((end = pending.indexOf('\n')) >= 0) { line(pending.slice(0, end)); pending = pending.slice(end + 1); }
      if (done) break;
    }
    if (pending) line(pending);
    dispatch();
  } catch (error) {
    await reader.cancel().catch(() => {});
    throw error;
  } finally { reader.releaseLock(); }
}

export function validateResult(result) {
  if (!result || !Array.isArray(result.posts)) throw new Error('搜索服务返回的数据格式不完整。');
  const seenPosts = new Set();
  const references = new Map();
  for (const post of result.posts) {
    if (typeof post.id !== 'string' || seenPosts.has(post.id) || !Array.isArray(post.events)) throw new Error('帖子数据缺少有效标识。');
    seenPosts.add(post.id);
    const seenQuestions = new Set();
    for (const event of post.events) {
      if (!Array.isArray(event.questions)) throw new Error('面试事件缺少题目数据。');
      for (const question of event.questions) {
        if (typeof question.qid !== 'string' || typeof question.text !== 'string' || seenQuestions.has(question.qid)) throw new Error('原文题目数据不完整。');
        seenQuestions.add(question.qid);
        references.set(JSON.stringify([post.id, question.qid]), question.text);
      }
    }
  }
  const claims = (result.claims || []).filter(claim => {
    if (typeof claim.text !== 'string' || !claim.citations?.length) return false;
    const sources = claim.citations.map(cite => references.get(JSON.stringify([cite.postId, cite.qid])));
    if (sources.some(text => text === undefined)) return false;
    const quotes = [...claim.text.matchAll(/[“「]([^”」]+)[”」]/g)].map(match => match[1]);
    return quotes.every(quote => sources.some(text => text.includes(quote)));
  });
  return { ...result, claims, omittedClaims: (result.claims?.length || 0) - claims.length };
}

export async function search(query, period, { signal, onProgress, config }) {
  if (config.mode === 'demo') {
    const stages = [
      ['understand', '正在理解问题', .12],
      ['retrieve', '正在检索面经', .32],
      ['backtrack', '正在回溯原帖', .55],
      ['answer', '正在整理总结', .74],
      ['validate', '正在校验出处', .88]
    ];
    for (const [stage, message, progress] of stages) {
      onProgress({ stage, message, progress });
      await delay(650, signal);
    }
    return validateResult(structuredClone(sampleResult));
  }
  const response = await fetch(config.apiBase.replace(/\/$/, '') + config.searchPath, {
    method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream, application/json' },
    body: JSON.stringify({ query, time_range: period }), signal
  });
  if (!response.ok) throw new Error(`搜索暂时无法完成（${response.status}），请稍后重试。`);
  if (!response.headers.get('content-type')?.includes('text/event-stream')) return validateResult(await response.json());
  let result;
  const relaxations = [];
  await consumeSSE(response.body, (event, payload) => {
    const type = event === 'message' ? payload.type : event;
    if (['error', 'failed'].includes(type)) throw new Error(payload.message || '搜索失败，请重试。');
    if (['progress', 'status'].includes(type)) onProgress(payload);
    if (type === 'relaxation') { relaxations.push(payload.message); onProgress({ message: payload.message, stage: 'relax' }); }
    if (['complete', 'done', 'result'].includes(type)) result = payload.result || payload;
  });
  if (!result) throw new Error('搜索连接已中断，请重试。');
  result.relaxations = [...new Set([...(result.relaxations || []), ...relaxations])];
  return validateResult(result);
}

export async function getPost(id, config, signal) {
  const response = await fetch(config.apiBase.replace(/\/$/, '') + config.postPath + encodeURIComponent(id), { signal });
  if (!response.ok) throw new Error('暂时无法读取帖子。');
  const post = await response.json();
  validateResult({ posts: [post], claims: [] });
  return post;
}
