/* 面筋 · 前端桥接：读者删掉不喜欢的面经（单用户 MVP）
 * 1. 帖子页工具栏加「删除这篇」：点两下确认 → 从面经库移除 → 自动翻到下一篇，底部给「撤销」；
 * 2. 面经库目录页底部列出删掉的面经，可以逐篇恢复。
 * 删除只是不再展示，帖子和划线笔记都还在库里。所有文字用 textContent 写入；只在需要时改 DOM。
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
  let content = { companies: [], posts: {} };
  try { content = JSON.parse($('content-data').textContent); } catch {}
  // 与前端 Core.sortPosts 同一规则
  const sortPosts = posts => [...posts].sort((a, b) => {
    if (!!a.template !== !!b.template) return a.template ? 1 : -1;
    const ad = Date.parse(a.date || ''), bd = Date.parse(b.date || '');
    return (Number.isFinite(bd) ? bd : -Infinity) - (Number.isFinite(ad) ? ad : -Infinity) || 0;
  });
  const current = () => { const m = location.hash.match(/^#post\/([^/]+)\/([^/]+)/); return m ? { cid: decodeURIComponent(m[1]), pid: decodeURIComponent(m[2]) } : null; };
  const go = hash => { history.replaceState(null, '', hash); location.reload(); };

  // ── 撤销条 ───────────────────────────────────────────────
  function undoBar(info) {
    document.querySelector('.mj-undo')?.remove();
    const bar = el('div', 'mj-undo'); bar.setAttribute('role', 'status');
    bar.append(el('span', '', `已从面经库删除「${info.title}」`));
    const undo = el('button', '', '撤销'); undo.type = 'button';
    undo.addEventListener('click', async () => {
      undo.disabled = true;
      try { await api(`/api/v2/posts/${encodeURIComponent(info.id)}/restore`, { method: 'POST' }); go(`#post/${encodeURIComponent(info.cid)}/${encodeURIComponent(info.id)}`); }
      catch (err) { undo.disabled = false; bar.firstChild.textContent = '没能撤销：' + err.message; }
    });
    bar.append(undo);
    document.body.append(bar);
    setTimeout(() => bar.remove(), 10000);
  }
  try {
    const just = JSON.parse(sessionStorage.getItem('mj-removed') || 'null');
    if (just) { sessionStorage.removeItem('mj-removed'); setTimeout(() => undoBar(just), 300); }
  } catch {}

  // ── 1. 帖子页的「删除这篇」 ─────────────────────────────
  async function remove(btn) {
    const cur = current();
    if (!cur) return;
    if (!btn.dataset.armed) {
      btn.dataset.armed = '1'; btn.textContent = '确定删除？再点一次';
      setTimeout(() => { if (btn.isConnected && !btn.disabled) { delete btn.dataset.armed; btn.textContent = '删除这篇'; } }, 4000);
      return;
    }
    btn.disabled = true; btn.textContent = '正在删除…';
    try {
      const r = await api(`/api/v2/posts/${encodeURIComponent(cur.pid)}/hide`, { method: 'POST' });
      const posts = sortPosts(content.posts?.[cur.cid] || []).filter(p => !p.template);
      const i = posts.findIndex(p => p.id === cur.pid);
      const next = posts[i + 1] || posts[i - 1];
      try { sessionStorage.setItem('mj-removed', JSON.stringify({ id: cur.pid, cid: cur.cid, title: r.title })); } catch {}
      go(next ? `#post/${encodeURIComponent(cur.cid)}/${encodeURIComponent(next.id)}` : `#company/${encodeURIComponent(cur.cid)}`);
    } catch (err) { btn.disabled = false; delete btn.dataset.armed; btn.textContent = '删除失败：' + err.message; }
  }
  function decorateReader() {
    const nav = document.querySelector('.reader-toolbar .post-navigation');
    if (!nav || nav.querySelector('.mj-remove')) return;
    const cur = current();
    if (!cur || !(content.posts?.[cur.cid] || []).some(p => !p.template)) return;
    const btn = el('button', 'mj-remove', '删除这篇'); btn.type = 'button';
    btn.title = '从面经库删掉这篇（可撤销，也可在面经库底部恢复）';
    btn.addEventListener('click', () => remove(btn));
    nav.prepend(btn);
  }

  // ── 2. 面经库底部：删掉的面经 ───────────────────────────
  let hidden = null;
  async function loadHidden() { try { hidden = await api('/api/v2/posts/hidden'); } catch { hidden = []; } decorate(); }
  function decorateLibrary() {
    if (!/^#library\b/.test(location.hash) || !hidden?.length) return;
    const foot = document.querySelector('#magazine .site-footer');
    if (!foot || document.querySelector('.mj-hidden-box')) return;
    const box = el('details', 'mj-hidden-box mag-wrap');
    box.append(el('summary', '', `你从面经库删掉了 ${hidden.length} 篇面经 · 查看或恢复`));
    const list = el('ul', 'mj-hidden-list');
    hidden.forEach(h => {
      const li = el('li');
      li.append(el('span', 'mj-hidden-title', h.title), el('small', '', `删除于 ${h.hiddenAt}`));
      const back = el('button', 'underlined', '恢复'); back.type = 'button';
      back.addEventListener('click', async () => {
        back.disabled = true;
        try { await api(`/api/v2/posts/${encodeURIComponent(h.id)}/restore`, { method: 'POST' }); go('#library'); }
        catch (err) { back.disabled = false; back.textContent = '恢复失败：' + err.message; }
      });
      li.append(back); list.append(li);
    });
    box.append(list);
    foot.before(box);
  }

  function decorate() { decorateReader(); decorateLibrary(); }
  const mag = $('magazine');
  let scheduled = false;
  const schedule = () => { if (scheduled) return; scheduled = true; requestAnimationFrame(() => { scheduled = false; decorate(); }); };
  if (mag) new MutationObserver(schedule).observe(mag, { childList: true, subtree: true });
  window.addEventListener('hashchange', () => setTimeout(decorate, 0));
  decorate();
  loadHidden();
})();
