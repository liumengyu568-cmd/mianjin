import { search, delay, safeUrl } from './api.js';
import { renderSummary, renderPost } from './render.js';

const config = { mode: 'demo', apiBase: '', searchPath: '/search', postPath: '/post/', jamUrl: '', ...window.MIANJIN_CONFIG };
const $ = id => document.getElementById(id);
const home = $('home'), reading = $('reading'), appliance = $('appliance'), query = $('query');
const state = { phase: 'idle', result: null, controller: null, view: 'summary', scrollY: 0, postId: null, query: '' };
const stageProgress = { understand: .12, retrieve: .32, backtrack: .55, judge: .62, relax: .35, answer: .76, validate: .88 };
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
$('demo-notice').hidden = config.mode !== 'demo';

function announce(message = '') { $('status').textContent = message; }
function setPhase(phase) {
  state.phase = phase;
  appliance.dataset.state = phase;
  if (phase === 'idle' || phase === 'ready') appliance.style.setProperty('--lever-travel', '0');
  const busy = ['baking', 'ready'].includes(phase);
  $('lever').disabled = busy;
  query.readOnly = busy;
  $('period').disabled = busy;
  $('cancel').hidden = !busy;
  $('search-form').setAttribute('aria-busy', String(busy));
}

function progress(event) {
  announce(event.message || '正在烘烤');
  const raw = Number.isFinite(event.progress) ? event.progress : stageProgress[event.stage] ?? .2;
  const normalized = Math.max(0, Math.min(.9, raw));
  appliance.style.setProperty('--lever-travel', String(1 - normalized));
}

function showHome({ focus = true } = {}) {
  state.controller?.abort(); state.controller = null;
  setPhase('idle');
  reading.hidden = true; home.hidden = false;
  $('home-message').hidden = true; announce();
  window.scrollTo(0, 0);
  if (focus) query.focus({ preventScroll: true });
}

function selectView(view) {
  state.view = view;
  $('summary-tab').toggleAttribute('aria-current', view === 'summary');
  $('posts-tab').toggleAttribute('aria-current', view === 'posts');
  $(view === 'summary' ? 'summary-tab' : 'posts-tab').setAttribute('aria-current', 'page');
  $('view-dial').classList.toggle('posts', view === 'posts');
}

function summary({ restore = false } = {}) {
  home.hidden = true; reading.hidden = false; selectView('summary');
  const heading = renderSummary($('reading-content'), state.result, state.query, {
    citation: cite => { state.scrollY = window.scrollY; post(cite.postId, cite.qid); },
    refine: value => { showHome(); query.value = value; $('search-form').requestSubmit(); }
  });
  if (restore) window.scrollTo(0, state.scrollY);
  else { window.scrollTo(0, 0); heading.focus({ preventScroll: true }); }
}

function post(id, qid) {
  selectView('posts'); state.postId = id || state.result.posts[0].id;
  const { heading, target } = renderPost($('reading-content'), state.result, state.postId, qid, {
    back: () => summary({ restore: true }), select: newId => post(newId)
  });
  if (target) requestAnimationFrame(() => { target.scrollIntoView({ block: 'center', behavior: reducedMotion.matches ? 'instant' : 'smooth' }); target.focus({ preventScroll: true }); });
  else { window.scrollTo(0, 0); heading.focus({ preventScroll: true }); }
}

async function submit(event) {
  event.preventDefault();
  if (['baking', 'ready'].includes(state.phase)) return;
  const value = query.value.trim();
  if (!value) { query.focus(); return; }
  state.controller?.abort();
  const controller = new AbortController(); state.controller = controller;
  state.query = value; state.scrollY = 0;
  $('home-message').hidden = true;
  setPhase('baking'); progress({ progress: 0, message: '开始烘烤' });
  try {
    const result = await search(value, $('period').value, { signal: controller.signal, config, onProgress: progress });
    if (controller.signal.aborted || state.controller !== controller) return;
    if (!result.posts.length) {
      setPhase('idle'); announce();
      $('home-message').textContent = [...(result.relaxations || []), '暂无相关面经，试试其他公司或岗位。'].join(' ');
      $('home-message').hidden = false; return;
    }
    state.result = result;
    setPhase('ready'); announce('烤好啦');
    // Search stays visible throughout the completed-toast keyframe.
    await delay(reducedMotion.matches ? 300 : 1550, controller.signal);
    if (state.controller === controller) summary();
  } catch (error) {
    if (controller.signal.aborted || state.controller !== controller) return;
    setPhase('idle'); announce();
    $('home-message').textContent = error.message || '烘烤遇到问题，请重试。';
    $('home-message').hidden = false;
  } finally {
    if (state.controller === controller) state.controller = null;
  }
}

$('search-form').addEventListener('submit', submit);
query.addEventListener('keydown', event => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); $('search-form').requestSubmit(); }
});
$('cancel').addEventListener('click', () => showHome());
$('restart').addEventListener('click', () => showHome());
$('summary-tab').addEventListener('click', () => { if (state.view !== 'summary') summary({ restore: true }); });
$('posts-tab').addEventListener('click', () => {
  if (state.view !== 'posts') { state.scrollY = window.scrollY; post(state.postId); }
});
document.querySelectorAll('.jam-action').forEach(button => button.addEventListener('click', () => {
  const url = safeUrl(config.jamUrl);
  if (url) window.open(url, '_blank', 'noopener,noreferrer');
  else $('jam-dialog').showModal();
}));
$('jam-dialog').addEventListener('click', event => {
  if (event.target !== $('jam-dialog')) return;
  const bounds = event.target.getBoundingClientRect();
  if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) event.target.close();
});
window.addEventListener('pagehide', () => state.controller?.abort());
