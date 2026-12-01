/* 面筋 · 前端桥接：添加关注公司（单用户 MVP）
 * 由我们维护，导入新版前端时自动挂到页面末尾；不改前端 Agent 的代码，只做三件事：
 * 1. 接管「添加关注公司」弹窗的提交：识别公司 → 确认卡片 → 开始烤制；
 * 2. 在公司目录格子和公司页上显示烤制状态，公司页可取消关注；
 * 3. 烤制中定时查询进度，有新帖上架时提示并刷新目录。
 * 所有文字用 textContent 写入。
 */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const api = async (url, opt = {}) => {
    const r = await fetch(url, { headers: { 'Content-Type': 'application/json' }, ...opt });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || `请求失败（${r.status}）`);
    return d;
  };
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; };

  // 旧版只存在浏览器里的「关注」已由后端接管，清掉避免目录里出现重复的空公司
  try { localStorage.removeItem('mianjin-followed-v1'); } catch {}

  let content = { companies: [] };
  try { content = JSON.parse($('content-data').textContent); } catch {}
  let follows = content.companies.filter(c => c.custom).map(c => ({ id: c.id, name: c.name, ...c.bake }));
  const byId = id => follows.find(f => f.id === id);

  const PAUSED = { paused: '抓取已暂停', cooldown: '验证码冷却中', off_hours: '非活跃时段', daily_cap: '今日额度已满' };
  function statusText(f) {
    const n = `${f.done} / ${f.target}`;
    const pause = PAUSED[f.queueState] ? `（${PAUSED[f.queueState]}${f.queueResumeAt ? '，预计 ' + f.queueResumeAt + ' 继续' : ''}）` : '';
    switch (f.status) {
      case 'baking': return f.running ? `正在烤 · 已上架 ${n}` : f.ahead ? `排队中 · 前面还有 ${f.ahead} 家 · ${n}${pause}` : `等待开烤 · ${n}${pause}`;
      case 'waiting': return `今天烤完了 · 已上架 ${n} · 明天补烤`;
      case 'partial': return `暂时只找到 ${f.done} 篇`;
      case 'empty': return '小红书上暂时没有找到面经';
      default: return '';
    }
  }

  // ── 1. 添加关注公司弹窗 ──────────────────────────────────
  const form = $('add-form');
  let panel = null, busy = false;
  // 前端原来的说明是「只存浏览器、不抓取」，现在已经接上后端，换成真实说明
  form.querySelectorAll('p.small').forEach(p => { if (/浏览器|抓取/.test(p.textContent)) p.textContent = '确认公司名后，会去小红书为你烤 5 篇面经，烤好的页面只有你能看到。'; });
  function submitBtn() { return form.querySelector('button[type="submit"]'); }
  function setError(text) { const e = $('add-error'); if (e) e.textContent = text || ''; }
  function resetPanel() { panel?.remove(); panel = null; const b = submitBtn(); if (b) { b.hidden = false; b.disabled = false; b.textContent = b.dataset.label || b.textContent; } }

  document.addEventListener('submit', async e => {
    if (e.target !== form) return;
    e.preventDefault(); e.stopImmediatePropagation();          // 不再走前端原来的「只存浏览器」逻辑
    if (busy) return;
    const name = $('company-name').value.trim();
    if (!name || [...name].length > 24) { setError('请输入 1—24 个字的公司名称。'); return; }
    const btn = submitBtn(); btn.dataset.label = btn.dataset.label || btn.textContent;
    busy = true; btn.disabled = true; btn.textContent = '识别中…'; setError('');
    try {
      const r = await api('/api/v2/follow/identify', { method: 'POST', body: JSON.stringify({ name }) });
      if (r.status === 'exists') {
        resetPanel();
        setError(`「${r.company.name}」已经在面经库里了。`);
        const go = el('button', 'underlined', '去看看 ↗'); go.type = 'button';
        go.addEventListener('click', () => { form.closest('dialog')?.close(); location.hash = 'company/' + r.company.id; });
        $('add-error').append(' ', go);
      } else if (r.status === 'confirm') {
        showConfirm(r);
      } else {
        resetPanel(); setError(r.message || '没能识别这个名字，请换个写法。');
      }
    } catch (err) { resetPanel(); setError(err.message); }
    finally { busy = false; if (!panel) { btn.disabled = false; btn.textContent = btn.dataset.label; } }
  }, true);

  function showConfirm(r) {
    panel?.remove();
    panel = el('div', 'mj-confirm');
    panel.append(el('p', 'mj-confirm-lead', r.is_company ? '确认后，会按下面的名字去小红书为你烤 5 篇面经：'
      : `没认出「${r.input}」是哪家公司，要按原名去找吗？`));
    let chosen = 0;
    const cards = r.candidates.map((c, i) => {
      const card = el('label', 'mj-cand');
      const radio = el('input'); radio.type = 'radio'; radio.name = 'mj-cand'; radio.checked = i === 0;
      radio.addEventListener('change', () => { chosen = i; });
      const body = el('span', 'mj-cand-body');
      body.append(el('strong', '', c.name), el('small', '', c.note || ''));
      const alias = el('input', 'mj-aliases'); alias.value = (c.aliases || []).join('，');
      alias.setAttribute('aria-label', `${c.name} 的别名，用逗号分隔`); alias.placeholder = '别名（可删改，用逗号分隔）';
      body.append(alias);
      if (r.candidates.length > 1) card.append(radio);
      card.append(body);
      return { card, alias, c };
    });
    cards.forEach(x => panel.append(x.card));
    const row = el('div', 'mj-actions');
    const ok = el('button', 'solid', '确认，开始烤'); ok.type = 'button';
    const back = el('button', 'underlined', '改一下名字'); back.type = 'button';
    row.append(ok, back); panel.append(row);
    panel.append(el('p', 'mj-hint', '大约 10 分钟上架第一篇；先上架，不满 5 篇会每天补烤，最多 7 天。'));
    $('add-error').after(panel);
    submitBtn().hidden = true;
    back.addEventListener('click', () => { resetPanel(); $('company-name').focus(); });
    ok.addEventListener('click', async () => {
      const pick = cards[chosen];
      const aliases = pick.alias.value.split(/[，,、\s]+/).map(s => s.trim()).filter(Boolean);
      ok.disabled = true; ok.textContent = '正在下单…';
      try {
        const res = await api('/api/v2/follow', { method: 'POST', body: JSON.stringify({ name: pick.c.name, aliases }) });
        const id = res.company.id;
        try { sessionStorage.setItem('mj-just-followed', JSON.stringify({ id, name: res.company.name || pick.c.name })); } catch {}
        form.closest('dialog')?.close();
        if (res.status === 'exists') { location.hash = 'company/' + id; return; }
        location.hash = 'library'; location.reload();
      } catch (err) { ok.disabled = false; ok.textContent = '确认，开始烤'; setError(err.message); }
    });
  }
  form.closest('dialog')?.addEventListener('close', resetPanel);

  // ── 2. 目录格子和公司页上的烤制状态 ─────────────────────
  function decorate() {
    document.querySelectorAll('a.company-cell[href^="#company/u-"]').forEach(a => {
      // 只在文字变化时改 DOM：本函数由 MutationObserver 触发，无条件改动会自我触发、陷入死循环
      const f = byId(decodeURIComponent(a.getAttribute('href').slice('#company/'.length)));
      const text = (f && statusText(f)) || '';
      const old = a.querySelector('.mj-badge');
      if (old && old.textContent === text) return;
      old?.remove();
      if (text) a.querySelector('h2')?.after(el('p', `mj-badge mj-${f.status}`, text));
    });
    const m = location.hash.match(/^#company\/(u-[a-z0-9]+)/);
    const head = document.querySelector('.company-heading');
    if (m && head && !document.querySelector('.mj-banner')) {
      const f = byId(m[1]);
      if (!f) return;
      const box = el('div', 'mj-banner');
      const line = statusText(f) || `已烤好 ${f.done} 篇`;
      box.append(el('p', '', f.done ? `关注的公司 · ${line}` : `正在为你烤「${f.name}」的面经，${line}。第一篇大约 10 分钟后上架，可以先逛逛其他公司。`));
      const un = el('button', 'underlined', '取消关注'); un.type = 'button';
      un.addEventListener('click', async () => {
        if (!un.dataset.armed) { un.dataset.armed = '1'; un.textContent = '确定取消？再点一次'; return; }
        un.disabled = true;
        try { await api('/api/v2/follow/' + encodeURIComponent(f.id), { method: 'DELETE' }); location.hash = 'library'; location.reload(); }
        catch (err) { un.disabled = false; un.textContent = '取消失败：' + err.message; }
      });
      box.append(un);
      head.after(box);
    }
    // 目录里搜不到时，给一个「添加为关注公司」的入口
    const none = document.querySelector('.no-results');
    if (none && !none.querySelector('.mj-add-from-search')) {
      const q = (none.textContent.match(/「(.+?)」/) || [])[1];
      if (q) {
        const add = el('button', 'underlined mj-add-from-search', `把「${q}」加为关注公司 ↗`); add.type = 'button';
        add.addEventListener('click', () => { document.querySelector('[data-action="add"]')?.click(); setTimeout(() => { $('company-name').value = q; }, 50); });
        none.append(add);
      }
    }
  }
  const mag = $('magazine');
  let scheduled = false;
  const schedule = () => { if (scheduled) return; scheduled = true; requestAnimationFrame(() => { scheduled = false; decorate(); }); };
  if (mag) new MutationObserver(schedule).observe(mag, { childList: true, subtree: true });
  window.addEventListener('hashchange', () => setTimeout(decorate, 0));

  // ── 3. 进度轮询与提示 ─────────────────────────────────────
  function toast(text) { const t = $('toast'); if (!t) return; t.textContent = text; t.hidden = false; setTimeout(() => { t.hidden = true; }, 6000); }
  try {
    const just = JSON.parse(sessionStorage.getItem('mj-just-followed') || 'null');
    if (just) { sessionStorage.removeItem('mj-just-followed'); setTimeout(() => toast(`已开始为你烤「${just.name}」，上架后会出现在面经库里。`), 600); }
  } catch {}
  const active = () => follows.some(f => f.status === 'baking');
  async function poll() {
    if (!active()) return;
    try {
      const next = await api('/api/v2/follows');
      let grew = null;
      for (const f of next) { const old = byId(f.id); if (old && f.done > old.done) grew = f; }
      follows = next;
      decorate();
      if (grew) {
        toast(`「${grew.name}」新烤好一篇，已上架 ${grew.done} / ${grew.target}。`);
        if (/^#(library|company\/)/.test(location.hash)) setTimeout(() => location.reload(), 1500);   // 阅读原帖时不打断
      }
    } catch {}
  }
  setInterval(poll, 15000);
  decorate();
})();
