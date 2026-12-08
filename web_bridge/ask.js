/* 两处入口共用持久 RAG 问答；仅用 textContent 渲染模型内容。 */
(() => {
  const el = (tag, text, cls) => { const n = document.createElement(tag); if (text) n.textContent = text; if (cls) n.className = cls; return n; };
  const api = async (path, body) => {
    const r = await fetch('/api/v2/asks' + path, body === undefined ? {} : {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
    const d = await r.json(); if (!r.ok) throw Error(typeof d.detail === 'string' ? d.detail : '请求失败，请检查输入'); return d;
  };
  let panel, timer, current, focusFrom, generation = 0;
  function close() { generation++; clearTimeout(timer); panel?.remove(); panel = null; focusFrom?.focus?.({preventScroll:true}); }
  function frame() {
    close(); focusFrom = document.activeElement;
    panel = el('aside', '', 'mj-ask-panel'); panel.setAttribute('role','dialog'); panel.setAttribute('aria-label','问问面筋');
    const header = el('header'); const x = el('button','关闭 ×'); x.onclick = close;
    header.append(el('h2','问问面筋'), x); panel.append(header); document.body.append(panel); x.focus();
    panel.addEventListener('keydown', e => {if(e.key === 'Escape') {e.stopPropagation(); close();}});
    return panel;
  }
  function cite(c, posts) {
    for (const p of posts || []) for (const e of p.events || []) for (const q of e.questions || []) if(q.qid === c.qid) {
      const details = el('details'); details.append(el('summary', `${e.summary.company} · ${p.title} · ${q.original_no || ''}题`), el('blockquote', q.text));
      let data; try {data=JSON.parse(document.getElementById('content-data').textContent);}catch{}
      const match = Object.entries(data?.posts || {}).find(([, ps]) => ps.some(x=>x.id === p.post_id));
      if(match) { const a=el('a','阅读原帖 ↗'); a.href=`#post/${encodeURIComponent(match[0])}/${encodeURIComponent(p.post_id)}`; a.onclick=close; details.append(a); }
      if(/^https?:\/\//.test(p.url)) {const a=el('a','打开来源 ↗'); a.href=p.url; a.target='_blank'; a.rel='noopener noreferrer'; details.append(a);}
      return details;
    }
    return el('span','出处暂不可用');
  }
  function draw(record, root) {
    root.replaceChildren();
    if(record.context.quote) {
      root.append(el('blockquote',record.context.quote));
      const back=el('a','回到划线位置 ↗');
      back.href=`#post/${encodeURIComponent(record.context.companyId)}/${encodeURIComponent(record.context.post_id)}`;
      back.onclick=()=>{try{sessionStorage.setItem('mj-flash',String(record.note_id));}catch{}close();};
      root.append(back);
    }
    root.append(el('h3',record.query));
    const result=record.result || {};
    root.append(el('p', ({pending:'等待检索',running:record.step,empty:'暂未找到相关面经',error:record.error,done:'已保存到烘焙笔记本'})[record.status], 'mj-ask-status'));
    if(result.answer) {
      root.append(el('p',result.answer.sample_note));
      for(const b of result.answer.blocks || []) {
        const section=el('section','', 'mj-answer-block'); section.append(el('h4',b.kind === 'AI分析' ? '系统 · AI 分析' : `系统 · ${b.kind}`),el('p',b.text));
        for(const c of b.citations || []) section.append(cite(c,result.posts)); root.append(section);
      }
    }
    for(const log of result.relax_log || []) root.append(el('p',log));
    if(!result.answer && result.posts?.length) {root.append(el('p','已找到的相关原文：')); for(const p of result.posts) for(const e of p.events || []) for(const q of e.questions || []) if(q.hit) root.append(cite({qid:q.qid}, result.posts));}
    if(['error','empty'].includes(record.status)) {const retry=el('button','重新查找'); retry.onclick=async()=>{retry.disabled=true;try {await api('/'+record.id+'/retry',{}); watch(record.id,root);}catch(e){retry.disabled=false;root.append(el('p',e.message));}};root.append(retry);}
    const nb=el('a','去笔记本查看 ↗'); nb.href='#notebook';nb.onclick=close;root.append(nb);
  }
  async function watch(id, root) {
    const token=++generation; clearTimeout(timer); current=id;
    const poll=async()=>{try {const record=await api('/'+id);if(token!==generation || !root.isConnected)return;draw(record,root);if(['pending','running'].includes(record.status))timer=setTimeout(poll,1000);else document.dispatchEvent(new Event('mj-ask-saved'));}catch(e){if(token===generation){root.replaceChildren(el('p',e.message));const b=el('button','重新连接');b.onclick=()=>watch(id,root);root.append(b);}}};
    await poll();
  }
  async function submit(query, selection, scope, timeRange, root, button) {
    button.disabled=true;
    try {const record=await api('',{query,selection,scope,time_range:timeRange});document.dispatchEvent(new Event('mj-ask-saved'));if(root.isConnected)watch(record.id,root);}
    catch(e){root.append(el('p',e.message));button.disabled=false;}
  }
  function open({selection=null, query='', timeRange='all', immediate=false}={}) {
    const box=frame();if(selection)box.append(el('blockquote',selection.quote));
    const form=el('form');const ta=el('textarea');ta.maxLength=2000;ta.required=true;ta.value=query;ta.placeholder='围绕这段面经，你还想了解什么？';ta.setAttribute('aria-label','你的问题');
    const scope=el('select');scope.setAttribute('aria-label','搜索范围');for(const [v,t] of [['all','全部面经'],...(selection?[['company','当前公司']]:[])]){const o=el('option',t);o.value=v;scope.append(o);}
    const button=el('button','问问面筋');button.type='submit';form.append(ta,scope,button);box.append(form,el('p','从已收录的面经中找答案，提问与回答自动保存。'));
    if(selection) {const hints=el('div','', 'mj-ask-hints');for(const q of ['其他公司怎么问类似问题？','相关面经涉及哪些细节？','这类问题主要考察什么？']){const b=el('button',q);b.onclick=()=>{ta.value=q;ta.focus();};hints.append(b);}box.append(hints);}
    const output=el('div');output.setAttribute('aria-live','polite');box.append(output);
    form.onsubmit=e=>{e.preventDefault();if(!ta.value.trim())return;submit(ta.value.trim(),selection,scope.value,timeRange,output,button);};
    if(immediate) form.requestSubmit(); else ta.focus();
  }
  window.MianjinAsk={open, show: id=>{const root=el('div');frame().append(root);watch(id,root);}};
  // 捕获阶段拦截旧的演示提交，不再跳转公司列表。
  document.getElementById('search-form')?.addEventListener('submit', e=>{
    e.preventDefault();e.stopImmediatePropagation();const q=document.getElementById('query').value.trim();if(!q){location.hash='library';return;}open({query:q,timeRange:document.getElementById('period')?.value || 'all',immediate:true});
  },true);
  async function history() {
    if(!location.hash.startsWith('#notebook'))return;
    const host=document.querySelector('.mj-nb');if(!host)return;
    let section=host.querySelector('.mj-ask-history');if(!section){section=el('section','', 'mj-ask-history');host.append(section);}
    try {const records=await api('');if(!section.isConnected)return;section.replaceChildren(el('h2',`问问面筋 · ${records.length}`));for(const r of records){const row=el('article','', 'mj-nb-card');row.append(el('h3',r.query));if(r.context.quote)row.append(el('blockquote',r.context.quote));row.append(el('p',r.result.answer?.sample_note || ({error:r.error,empty:'未找到相关面经'})[r.status] || '检索中'));const b=el('button','查看回答与出处');b.onclick=()=>window.MianjinAsk.show(r.id);row.append(b);section.append(row);}}
    catch(e){section.replaceChildren(el('p',e.message));}
  }
  window.addEventListener('hashchange',()=>{close();setTimeout(history,0);});
  document.addEventListener('mj-ask-saved',history);setTimeout(history,0);
})();
