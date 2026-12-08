/* 面筋 · 前端桥接：划线笔记与「烘焙笔记本」（单用户 MVP）
 * 不改前端 Agent 的代码，只在它渲染好的原帖页上工作：
 * 1. 给原文段落标上来源（哪篇帖子、哪一段），只有原文（总结复盘 / 面试问题 / 反问环节）能划；
 * 2. 选中原文 → 浮出「记一笔」；右键或按 N 也能打开批注窗口；想法可以不写；草稿暂存在浏览器里；
 * 3. 已划的句子画上底色，悬停看想法，点击修改或删除；
 * 4. #notebook 是烘焙笔记本页：默认按公司分组，可按时间排；搜索；回到原文并闪一下；导出 Markdown。
 * 所有文字用 textContent 写入；只在内容真的变化时改 DOM（本脚本由 MutationObserver 触发，避免自我触发）。
 */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; };
  const api = async (url, opt = {}) => {
    const r = await fetch(url, { headers: { 'Content-Type': 'application/json' }, ...opt });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || `请求失败（${r.status}）`);
    return d;
  };
  const toast = text => {
    if (typeof notice === 'function') { notice(text); return; }       // 复用前端自己的提示条
    const t = $('toast'); if (!t) return; t.textContent = text; t.hidden = false; setTimeout(() => { t.hidden = true; }, 4800);
  };

  let content = { companies: [], posts: {} };
  try { content = JSON.parse($('content-data').textContent); } catch {}
  const KIND = { '总结复盘': 'reflection', '面试问题': 'questions', '反问环节': 'followups' };
  // 与前端 Core.sortPosts 同一规则：有日期的新的在前，模板最后
  const sortPosts = posts => [...posts].sort((a, b) => {
    if (!!a.template !== !!b.template) return a.template ? 1 : -1;
    const ad = Date.parse(a.date || ''), bd = Date.parse(b.date || '');
    return (Number.isFinite(bd) ? bd : -Infinity) - (Number.isFinite(ad) ? ad : -Infinity) || 0;
  });
  const routeCompany = () => { const m = location.hash.match(/^#post\/([^/]+)/); return m ? decodeURIComponent(m[1]) : null; };

  let notes = [];
  async function loadNotes() { try { notes = await api('/api/v2/notes'); } catch { notes = []; } refresh(); }

  // ── 1. 段落标记与划线绘制 ───────────────────────────────
  function annotate() {
    const cid = routeCompany();
    if (!cid) return;
    const posts = sortPosts(content.posts?.[cid] || []);
    document.querySelectorAll('.reader-slide').forEach((slide, i) => {
      const p = posts[i];
      if (!p || p.template) return;
      if (slide.dataset.mjPost !== p.id) slide.dataset.mjPost = p.id;
      slide.querySelectorAll('.editorial-section').forEach(sec => {
        const kind = KIND[sec.querySelector('.section-title h2')?.textContent.trim()];
        if (!kind) return;
        const paras = kind === 'reflection' ? sec.querySelectorAll('.prose > p') : sec.querySelectorAll('ol.question-list > li > p');
        paras.forEach((para, idx) => {
          const block = `${kind}:${idx}`;
          if (para.dataset.mjBlock !== block) para.dataset.mjBlock = block;
          paint(para, notes.filter(n => n.postId === p.id && n.block === block));
        });
      });
    });
  }

  function paint(para, list) {
    const sig = list.map(n => `${n.id}:${n.start}:${n.end}:${n.note ? 1 : 0}`).join('|');
    if ((para.dataset.mjSig || '') === sig) return;
    let m;
    while ((m = para.querySelector('mark.mj-hl'))) m.replaceWith(...m.childNodes);
    para.normalize();
    const text = para.textContent;
    for (const n of [...list].sort((a, b) => a.start - b.start)) {
      let s = n.start, e = n.end;
      if (text.slice(s, e) !== n.quote) { s = text.indexOf(n.quote); e = s + n.quote.length; }
      if (s < 0 || !n.quote) continue;
      wrap(para, s, e, n);
    }
    para.dataset.mjSig = sig;
  }

  function wrap(para, start, end, n) {
    const walker = document.createTreeWalker(para, NodeFilter.SHOW_TEXT);
    const segs = []; let pos = 0;
    for (let t; (t = walker.nextNode());) {
      const s = Math.max(start, pos), e = Math.min(end, pos + t.data.length);
      if (s < e) segs.push([t, s - pos, e - pos]);
      pos += t.data.length;
    }
    for (const [t0, s, e] of segs) {
      let t = t0;
      if (s > 0) t = t.splitText(s);
      if (e - s < t.data.length) t.splitText(e - s);
      const mark = el('mark', 'mj-hl' + (n.note ? ' mj-has-note' : ''));
      mark.dataset.noteId = n.id;
      mark.title = n.note ? n.note : '只划了线 · 点击写想法';
      t.replaceWith(mark); mark.append(t);
    }
  }

  // ── 2. 选中原文 → 记一笔 ────────────────────────────────
  function offsetIn(para, node, off) { const r = document.createRange(); r.selectNodeContents(para); r.setEnd(node, off); return r.toString().length; }
  const blockOf = node => (node?.nodeType === 1 ? node : node?.parentElement)?.closest('p[data-mj-block]');

  /** 当前选区是否是一段可划的原文；返回 {postId, companyId, block, start, end, quote, rect} / {error} / null */
  function readSelection() {
    const sel = getSelection();
    if (!sel || sel.isCollapsed || !sel.rangeCount) return null;
    const range = sel.getRangeAt(0);
    const a = blockOf(range.startContainer), b = blockOf(range.endContainer);
    const inReader = (a || b || blockOf(range.commonAncestorContainer)) || range.commonAncestorContainer.parentElement?.closest?.('.reader-slide');
    if (!inReader) return null;
    if (!a || a !== b) return { error: a || b ? '一次只能划一段原文' : '只能划帖子原文（总结复盘、面试问题、反问环节）', rect: range.getBoundingClientRect() };
    const raw = range.toString();
    let start = offsetIn(a, range.startContainer, range.startOffset), end = start + raw.length;
    const lead = raw.length - raw.trimStart().length, trail = raw.length - raw.trimEnd().length;
    start += lead; end -= trail;
    if (end <= start) return null;
    const postId = a.closest('.reader-slide')?.dataset.mjPost;
    if (!postId) return null;
    return { postId, companyId: routeCompany() || '', block: a.dataset.mjBlock, start, end,
      quote: a.textContent.slice(start, end), rect: range.getBoundingClientRect() };
  }

  const fab = el('button', 'mj-fab', '记一笔'); fab.type = 'button'; fab.hidden = true;
  fab.title = '把这句放进烘焙笔记本（也可以右键或按 N）';
  let fabSel = null;
  function showFab() {
    if (pop) return;
    const s = readSelection();
    fabSel = s && !s.error ? s : null;
    if (!s) { fab.hidden = true; return; }
    fab.textContent = s.error || '记想法 · 问问面筋';
    fab.classList.toggle('mj-fab-hint', !!s.error);
    fab.disabled = !!s.error;
    fab.hidden = false;
    const w = fab.offsetWidth || 80;
    fab.style.left = Math.max(8, Math.min(innerWidth - w - 8, s.rect.left + s.rect.width / 2 - w / 2)) + 'px';
    fab.style.top = (s.rect.top > 52 ? s.rect.top - 44 : s.rect.bottom + 10) + 'px';
  }
  let selTimer;
  document.addEventListener('selectionchange', () => { clearTimeout(selTimer); selTimer = setTimeout(showFab, 180); });
  document.addEventListener('scroll', () => { if (!fab.hidden && !pop) fab.hidden = true; }, true);
  fab.addEventListener('mousedown', e => e.preventDefault());      // 点按钮时别把选区清掉
  fab.addEventListener('click', () => { if (fabSel) openNew(fabSel); });
  document.addEventListener('contextmenu', e => {
    const s = readSelection();
    if (!s || s.error || !blockOf(e.target)) return;                // 不是原文选区时保留浏览器自己的右键菜单
    e.preventDefault(); openNew(s);
  });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && pop) { e.preventDefault(); closePop(); return; }
    if ((e.key === 'n' || e.key === 'N') && !e.metaKey && !e.ctrlKey && !e.altKey && !e.target.closest('input,textarea,select') && !pop) {
      const s = readSelection();
      if (s && !s.error) { e.preventDefault(); openNew(s); }
    }
  });

  // ── 批注窗口 ─────────────────────────────────────────────
  let pop = null;
  const LABEL = { questions: ['面试问题', '题'], reflection: ['总结复盘', '段'], followups: ['反问环节', '条'] };
  const labelOf = block => { const [k, i] = block.split(':'); return `${LABEL[k][0]}第 ${+i + 1} ${LABEL[k][1]}`; };
  const draftKey = s => `mj-note-draft:${s.postId}:${s.block}:${s.start}:${s.end}`;
  function closePop() { pop?.remove(); pop = null; fab.hidden = true; }
  function place(box, rect) {
    document.body.append(box);
    const w = box.offsetWidth, h = box.offsetHeight;
    box.style.left = Math.max(8, Math.min(innerWidth - w - 8, rect.left + rect.width / 2 - w / 2)) + 'px';
    box.style.top = (rect.bottom + h + 16 < innerHeight ? rect.bottom + 10 : Math.max(8, rect.top - h - 10)) + 'px';
  }
  function frame(title, quote) {
    closePop();
    pop = el('div', 'mj-pop'); pop.setAttribute('role', 'dialog'); pop.setAttribute('aria-label', '批注');
    pop.append(el('p', 'mj-pop-label', title), el('blockquote', 'mj-pop-quote', quote));
    const ta = el('textarea', 'mj-pop-text'); ta.rows = 3; ta.maxLength = 2000; ta.placeholder = '写点想法（可以不写，只划线也行）';
    const row = el('div', 'mj-actions');
    pop.append(ta, row);
    pop.addEventListener('keydown', e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); row.querySelector('.solid')?.click(); } });
    return { ta, row };
  }
  function openNew(s) {
    const { ta, row } = frame(`${labelOf(s.block)} · 原文`, s.quote);
    try { ta.value = localStorage.getItem(draftKey(s)) || ''; } catch {}
    ta.addEventListener('input', () => { try { ta.value.trim() ? localStorage.setItem(draftKey(s), ta.value) : localStorage.removeItem(draftKey(s)); } catch {} });
    const ok = el('button', 'solid', '放进烘焙笔记本'); ok.type = 'button';
    const no = el('button', 'underlined', '取消'); no.type = 'button';
    row.append(ok, no, el('span', 'mj-kbd', '⌘/Ctrl + Enter 保存 · Esc 取消'));
    no.addEventListener('click', closePop);
    ok.addEventListener('click', async () => {
      ok.disabled = true; ok.textContent = '正在放进去…';
      try {
        const n = await api('/api/v2/notes', { method: 'POST', body: JSON.stringify({ ...s, rect: undefined, note: ta.value }) });
        try { localStorage.removeItem(draftKey(s)); } catch {}
        notes.push(n); closePop(); getSelection()?.removeAllRanges(); refresh();
        toast('已放进烘焙笔记本。');
      } catch (err) { ok.disabled = false; ok.textContent = '放进烘焙笔记本'; toast('没放进去：' + err.message); }
    });
    const ask = el('button', 'underlined', '问问面筋'); ask.type = 'button';
    row.prepend(ask);
    ask.addEventListener('click', () => { closePop(); window.MianjinAsk.open({ selection: { ...s, rect: undefined, note: '' } }); });
    place(pop, s.rect); ta.focus();
  }
  function openEdit(n, rect) {
    const { ta, row } = frame(`${n.label} · 原文`, n.quote);
    ta.value = n.note || '';
    const ok = el('button', 'solid', '保存'); ok.type = 'button';
    const del = el('button', 'underlined mj-danger', '删除这条划线'); del.type = 'button';
    const no = el('button', 'underlined', '取消'); no.type = 'button';
    row.append(ok, del, no);
    no.addEventListener('click', closePop);
    ok.addEventListener('click', async () => {
      ok.disabled = true;
      try { await saveNote(n, ta.value); closePop(); toast('已更新。'); }
      catch (err) { ok.disabled = false; toast('没保存上：' + err.message); }
    });
    del.addEventListener('click', async () => {
      if (!del.dataset.armed) { del.dataset.armed = '1'; del.textContent = '确定删除？再点一次'; return; }
      try { await removeNote(n); closePop(); toast('已删除。'); } catch (err) { toast('没删掉：' + err.message); }
    });
    const ask = el('button', 'underlined', '问问面筋'); ask.type = 'button'; row.prepend(ask);
    ask.addEventListener('click', () => { closePop(); window.MianjinAsk.open({ selection: { ...n, note: '' } }); });
    place(pop, rect); ta.focus();
  }
  async function saveNote(n, text) {
    const r = await api('/api/v2/notes/' + n.id, { method: 'PATCH', body: JSON.stringify({ note: text }) });
    n.note = r.note; refresh();
  }
  async function removeNote(n) {
    await api('/api/v2/notes/' + n.id, { method: 'DELETE' });
    notes = notes.filter(x => x.id !== n.id); refresh();
  }
  document.addEventListener('mousedown', e => { if (pop && !pop.contains(e.target) && e.target !== fab) closePop(); });
  document.addEventListener('click', e => {
    const mark = e.target.closest?.('mark.mj-hl');
    if (!mark || !getSelection().isCollapsed) return;
    const n = notes.find(x => String(x.id) === mark.dataset.noteId);
    if (n) openEdit(n, mark.getBoundingClientRect());
  });

  // ── 3. 刊头入口 ──────────────────────────────────────────
  function decorateMast() {
    const text = notes.length ? `烘焙笔记本 · ${notes.length}` : '烘焙笔记本';
    document.querySelectorAll('#magazine .masthead').forEach(head => {
      let a = head.querySelector('.mj-nb-link');
      if (!a) { a = el('a', 'mj-nb-link'); a.href = '#notebook'; head.querySelector('.wordmark')?.after(a); }
      if (a.textContent !== text) a.textContent = text;
      const cur = location.hash.startsWith('#notebook');
      if (a.classList.contains('current') !== cur) a.classList.toggle('current', cur);
    });
  }

  // ── 4. 烘焙笔记本页 ──────────────────────────────────────
  const nb = { group: localStorage.getItem('mj-nb-group') || 'company', q: '' };
  const isNotebook = () => /^#notebook\b/.test(location.hash);
  function renderNotebook() {
    const mag = $('magazine');
    $('home').hidden = true; mag.hidden = false;
    document.body.classList.remove('reader-mode');
    document.title = '烘焙笔记本 · 面筋';
    mag.innerHTML = typeof mast === 'function' ? mast('烘焙笔记本') : '<header class="masthead mag-wrap"><a href="#home" class="wordmark">面筋</a><a class="mast-back" href="#library">↖</a></header>';
    const wrap = el('div', 'mag-wrap mj-nb');
    const head = el('section', 'directory-head mj-nb-head');
    const h1 = el('h1', 'page-title', '烘焙笔记本'); h1.tabIndex = -1;
    head.append(h1, el('p', '', '在原帖里划下的句子和想法都在这里。点「回到原文」会翻到那一句。'));
    const bar = el('div', 'index-bar');
    const count = el('h2', '');
    const tools = el('div', 'directory-tools');
    const search = el('input', 'filter-input'); search.type = 'search'; search.placeholder = '搜原文或想法'; search.value = nb.q;
    search.setAttribute('aria-label', '搜索笔记');
    const sort = el('select', 'mj-nb-sort'); sort.setAttribute('aria-label', '排列方式');
    [['company', '按公司'], ['time', '按时间']].forEach(([v, t]) => { const o = el('option', '', t); o.value = v; o.selected = nb.group === v; sort.append(o); });
    const exp = el('a', 'underlined mj-nb-export', '导出 Markdown ↓'); exp.href = '/api/v2/notes/export.md';
    tools.append(search, sort, exp); bar.append(count, tools);
    const list = el('div', 'mj-nb-list');
    wrap.append(head, bar, list);
    mag.append(wrap);
    if (typeof footer === 'function') mag.insertAdjacentHTML('beforeend', footer());
    if (typeof hydrate === 'function') hydrate(mag);
    search.addEventListener('input', () => { nb.q = search.value; fill(list, count); });
    sort.addEventListener('change', () => { nb.group = sort.value; try { localStorage.setItem('mj-nb-group', nb.group); } catch {} fill(list, count); });
    fill(list, count);
    decorateMast();
    window.scrollTo(0, 0);
    requestAnimationFrame(() => h1.focus({ preventScroll: true }));
  }

  function fill(list, count) {
    const q = nb.q.trim().toLowerCase();
    const shown = notes.filter(n => !q || (n.quote + '\n' + n.note + '\n' + n.postTitle + '\n' + n.companyName).toLowerCase().includes(q));
    count.textContent = q ? `找到 ${shown.length} 条` : `共 ${notes.length} 条`;
    list.replaceChildren();
    if (!notes.length) {
      const empty = el('div', 'empty-note');
      empty.append(el('h2', '', '还没有笔记'), el('p', '', '打开任意一篇面经，选中原文里的一句，点「记一笔」（或右键、按 N），它就会出现在这里。'));
      const go = el('a', 'underlined', '去面经库 ↗'); go.href = '#library'; empty.append(go);
      list.append(empty); return;
    }
    if (!shown.length) { list.append(el('p', 'empty-note', `没有包含「${nb.q.trim()}」的笔记。`)); return; }
    if (nb.group === 'time') {
      const g = el('section', 'mj-nb-group');
      [...shown].sort((a, b) => (b.createdAt || '').localeCompare(a.createdAt || '')).forEach(n => g.append(card(n, true)));
      list.append(g); return;
    }
    const groups = new Map();
    shown.forEach(n => { const k = n.companyName; if (!groups.has(k)) groups.set(k, new Map()); const posts = groups.get(k); if (!posts.has(n.postId)) posts.set(n.postId, []); posts.get(n.postId).push(n); });
    for (const [company, posts] of groups) {
      const g = el('section', 'mj-nb-group');
      const total = [...posts.values()].reduce((s, a) => s + a.length, 0);
      const h = el('h2', 'mj-nb-company', company); h.append(el('span', 'mj-nb-n', ` ${total} 条`));
      g.append(h);
      for (const items of posts.values()) {
        g.append(el('h3', 'mj-nb-post', items[0].postTitle));
        items.sort((a, b) => a.block.localeCompare(b.block, 'en', { numeric: true }) || a.start - b.start).forEach(n => g.append(card(n, false)));
      }
      list.append(g);
    }
  }

  function card(n, withSource) {
    const c = el('article', 'mj-nb-card');
    if (withSource) c.append(el('p', 'mj-nb-source', `${n.companyName} · ${n.postTitle}`));
    c.append(el('blockquote', 'mj-nb-quote', n.quote));
    const meta = el('p', 'mj-nb-meta', `${n.label}${n.stale ? ' · 原文位置已变化' : ''} · ${n.createdAt || ''}`);
    c.append(meta);
    const body = el('p', 'mj-nb-note' + (n.note ? '' : ' mj-empty'), n.note || '只划了线，还没写想法。');
    c.append(body);
    const row = el('div', 'mj-actions');
    const back = el('a', 'underlined', '回到原文 ↗');
    const known = content.companies?.some(x => x.id === n.companyId) && content.posts?.[n.companyId]?.some(p => p.id === n.postId);
    if (known && !n.stale) {
      back.href = `#post/${encodeURIComponent(n.companyId)}/${encodeURIComponent(n.postId)}`;
      back.addEventListener('click', () => { try { sessionStorage.setItem('mj-flash', String(n.id)); } catch {} });
    } else { back.classList.add('mj-disabled'); back.title = '这篇帖子已不在面经库里'; }
    const edit = el('button', 'underlined', n.note ? '修改想法' : '写想法'); edit.type = 'button';
    const del = el('button', 'underlined mj-danger', '删除'); del.type = 'button';
    row.append(back, edit, del); c.append(row);
    edit.addEventListener('click', () => {
      if (c.querySelector('textarea')) return;
      const ta = el('textarea', 'mj-pop-text'); ta.rows = 3; ta.maxLength = 2000; ta.value = n.note || ''; ta.placeholder = '写点想法';
      const save = el('button', 'solid', '保存'); save.type = 'button';
      const cancel = el('button', 'underlined', '取消'); cancel.type = 'button';
      const r2 = el('div', 'mj-actions'); r2.append(save, cancel);
      body.replaceWith(ta); row.replaceWith(r2); ta.focus();
      const restore = () => { ta.replaceWith(body); r2.replaceWith(row); };
      cancel.addEventListener('click', restore);
      ta.addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); restore(); } if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) save.click(); });
      save.addEventListener('click', async () => {
        save.disabled = true;
        try { await saveNote(n, ta.value); } catch (err) { save.disabled = false; toast('没保存上：' + err.message); }
      });
    });
    del.addEventListener('click', async () => {
      if (!del.dataset.armed) { del.dataset.armed = '1'; del.textContent = '确定删除？再点一次'; return; }
      try { await removeNote(n); toast('已删除。'); } catch (err) { toast('没删掉：' + err.message); }
    });
    return c;
  }

  // ── 回到原文后闪一下 ─────────────────────────────────────
  function flash() {
    let id; try { id = sessionStorage.getItem('mj-flash'); } catch {}
    if (!id) return;
    const mark = document.querySelector(`mark.mj-hl[data-note-id="${CSS.escape(id)}"]`);
    if (!mark) return;
    try { sessionStorage.removeItem('mj-flash'); } catch {}
    setTimeout(() => {                                             // 等前端把轨道滚到这篇
      mark.closest('.reader-slide')?.scrollTo({ top: Math.max(0, mark.offsetTop - 160), behavior: 'smooth' });
      document.querySelectorAll(`mark.mj-hl[data-note-id="${CSS.escape(id)}"]`).forEach(m => {
        m.classList.remove('mj-flash'); void m.offsetWidth; m.classList.add('mj-flash');
        setTimeout(() => m.classList.remove('mj-flash'), 2400);
      });
    }, 450);
  }

  // ── 调度 ─────────────────────────────────────────────────
  function refresh() {
    if (isNotebook()) {
      const list = document.querySelector('.mj-nb-list'), count = document.querySelector('#magazine .index-bar h2');
      if (list && count) fill(list, count); else renderNotebook();
    }
    annotate(); decorateMast(); flash();
  }
  const mag = $('magazine');
  let scheduled = false;
  const schedule = () => { if (scheduled) return; scheduled = true; requestAnimationFrame(() => { scheduled = false; if (!isNotebook()) { annotate(); flash(); } decorateMast(); }); };
  if (mag) new MutationObserver(schedule).observe(mag, { childList: true, subtree: true });
  // 前端的路由把不认识的地址当首页；我们的监听排在它后面，接着把 #notebook 渲染出来
  window.addEventListener('hashchange', () => { closePop(); if (isNotebook()) renderNotebook(); });
  document.body.append(fab);
  if (isNotebook()) renderNotebook();
  document.addEventListener('mj-ask-saved', loadNotes);
  loadNotes();
})();
