/* 来点果酱：可恢复的人工筛选与定稿。模型文字仅通过 textContent 展示。 */
(() => {
  'use strict';
  const $ = (tag, text, cls) => { const n=document.createElement(tag); if(text!==undefined)n.textContent=text; if(cls)n.className=cls; return n; };
  const view=$('section',undefined,'jam'); view.id='jam-view'; view.hidden=true; document.getElementById('app').append(view);
  let epoch=0, timer, draftDirty=false, pendingSelection=Promise.resolve();
  const api=async(path,body,method='POST')=>{const r=await fetch('/api/jam'+path,body===undefined?{}:{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}); const d=await r.json(); if(!r.ok)throw Error(typeof d.detail==='string'?d.detail:'请求失败，请检查输入'); return d;};
  const link=(text,href)=>{const a=$('a',text);a.href=href;return a;};
  const button=(text,fn,primary=false)=>{const b=$('button',text,primary?'jam-primary':'jam-text-button');b.type='button';b.onclick=fn;return b;};
  function source(s){try{const u=new URL(s.url);if(!['https:','http:'].includes(u.protocol))return $('span','来源不可用');}catch{return $('span','来源不可用');}const a=link((s.label||s.title||'来源')+' ↗',s.url);a.target='_blank';a.rel='noopener noreferrer';return a;}
  function showError(e){const n=view.querySelector('.jam-notice');if(n){n.className='jam-notice jam-error';n.textContent=e.message||String(e);}}
  function note(text){const n=view.querySelector('.jam-notice');if(n){n.className='jam-notice';n.textContent=text;}}
  async function action(b,fn){b.disabled=true;try{await fn();}catch(e){showError(e);}finally{if(b.isConnected)b.disabled=false;}}
  function frame(title,date,back='#jam',backText='返回日报'){
    view.replaceChildren();const mast=$('header',undefined,'jam-mast');mast.append(link('面筋','#home'),$('span','来点果酱'));view.append(mast);
    const nav=$('nav',undefined,'jam-nav');nav.append(link('← '+backText,back));view.append(nav);
    const hero=$('header',undefined,'jam-hero');const words=$('div');words.append($('p',date),$('h1',title));const jar=$('img');jar.src='/fe-assets/jam.png';jar.alt='';hero.append(words,jar);view.append(hero);
    const notice=$('div','', 'jam-notice');notice.setAttribute('role','status');view.append(notice);return nav;
  }
  const statusName={review:'待确认',draft:'待定稿',processing:'整理未完成',failed:'需要处理',published:'已定稿'};
  function poll(fn){clearTimeout(timer);timer=setTimeout(fn,2500);}
  async function waitJob(token,runId){
    if(token!==epoch)return;
    try{const d=await api('/runs');if(token!==epoch)return;
      if(d.job.status==='running'){note('正在整理，请稍候。离开页面后仍会继续。');poll(()=>waitJob(token,runId));return;}
      if(d.job.status==='failed'){await render();showError(Error(d.job.error||'任务失败，请重试'));return;}
      const r=d.runs.find(r=>r.id===runId)||d.runs[0];
      const next=r?.status==='draft'?'#jam/draft/'+r.id:r?.status==='review'?'#jam/review/'+r.id:r?.status==='published'?'#jam/read/'+r.id:null;
      if(next&&location.hash!==next)location.hash=next;else render();
    }catch(e){if(token===epoch)showError(e);}
  }
  async function home(rid,token){
    const d=await api('/runs');if(token!==epoch)return;
    const published=d.runs.filter(r=>r.status==='published');const current=published.find(r=>r.id===rid)||published[0];
    const nav=frame('Agent竞对动态追踪',current?.date||'每日竞对动态','#library','返回面经库');
    if(published.length){const dates=$('select');dates.setAttribute('aria-label','选择日报日期');published.forEach(r=>{const o=$('option',r.date);o.value=r.id;o.selected=r.id===current.id;dates.append(o);});dates.onchange=()=>location.hash='#jam/read/'+dates.value;nav.append(dates);}
    const unfinished=d.runs.filter(r=>r.status!=='published');
    for(const r of unfinished){const row=$('div',undefined,'jam-line');row.append($('span',r.date+' · '+statusName[r.status]));
      if(r.status==='review'||r.status==='draft')row.append(link(r.status==='review'?'挑选事件 →':'查看稿件 →','#jam/'+(r.status==='review'?'review/':'draft/')+r.id));
      else if(!r.coverage_blocked) {const b=button('继续整理 →',()=>action(b,async()=>{await api('/runs/'+r.id+'/resume',{force:false});waitJob(token,r.id);}));row.append(b);if(r.has_draft)row.append(link('查看稿件 →','#jam/draft/'+r.id));}
      view.append(row);
      if(r.coverage_blocked){
        const coverage=r.coverage||{};
        const box=$('div',undefined,'jam-warning');
        box.append($('p',`来源待补全 · ${coverage.confirmed||0}/${coverage.total||0} 个来源可确认。本次扫描日期：${r.date}。`),$('p','恢复旧任务会复用原扫描结果，不会重新抓取。可以重新扫描今日动态，或接受本期来源不完整后继续筛选。'));
        const retry=button('重新扫描今日动态 →',()=>action(retry,async()=>{await api('/scan',{});waitJob(token);}));retry.disabled=d.job.status==='running';box.append(retry);
        const details=$('details');details.append($('summary','查看未确认来源'));
        for(const source of coverage.failed_sources||[])details.append($('p',source.name+'：'+source.error));box.append(details);view.append(box);
      }
      if(r.error){const detail=$('details',undefined,'jam-warning');detail.append($('summary',r.coverage_blocked?'其他处理方式':'查看原因'),$('p',r.error));
        if(r.error.includes('覆盖率')){const b=button('接受本期来源不完整，继续',()=>action(b,async()=>{await api('/runs/'+r.id+'/resume',{force:true});waitJob(token,r.id);}));detail.append(b);}view.append(detail);}
    }
    const bar=$('div',undefined,'jam-line');const scan=button(d.baseline?'整理今日动态 →':'初始化追踪 →',()=>action(scan,async()=>{await api(d.baseline?'/scan':'/baseline',{});waitJob(token);}));scan.disabled=d.job.status==='running';bar.append($('span',d.job.status==='running'?'正在整理…':''),scan);view.append(bar);
    if(d.job.status==='running')waitJob(token,d.job.run_id);
    else if(d.job.status==='failed')showError(Error(d.job.error));
    if(!current){view.append($('p',unfinished.length?'尚无已定稿日报。请先确认上方稿件。':'还没有日报，点击“整理今日动态”开始。','jam-empty'));return;}
    const news=await api('/runs/'+current.id+'/news');if(token!==epoch)return;
    const list=$('ol',undefined,'jam-list');for(const [i,item]of news.items.entries()){const row=$('li',undefined,'jam-item');const body=$('div',undefined,'jam-copy');body.append($('h2',item.title),$('p',item.summary));for(const s of item.links||[])body.append(source(s));row.append($('span',String(i+1).padStart(2,'0'),'jam-num'),body);list.append(row);}view.append(list);
    if(!news.items.length)view.append($('p','本期没有经确认的竞对事件。','jam-empty'));
  }
  async function review(rid,token){
    const d=await api('/runs/'+rid+'/review');if(token!==epoch)return;
    if(d.status!=='review'){if(d.status==='draft'||d.status==='published'){location.hash='#jam/draft/'+rid;return;}frame('正在生成稿件',d.date);const state=await api('/runs');if(state.job.status==='running')waitJob(token,rid);else{view.append(link('返回日报继续处理 →','#jam'));showError(Error(state.job.error||'写作尚未完成，请返回日报继续整理。'));}return;}
    frame('挑选今日事件','Agent竞对动态追踪 · '+d.date);
    const selected=new Set(d.selected);const tabs=$('nav',undefined,'jam-tabs');const list=$('ul',undefined,'jam-list');view.append(tabs,list);
    let tab='selected',saveCount=0;const footer=$('div',undefined,'jam-actions');const count=$('span');const confirm=button('确认并生成 →',()=>action(confirm,async()=>{await pendingSelection;await api('/runs/'+rid+'/review',{selected:[...selected],revision:d.revision,confirm:true},'PUT');draftDirty=false;waitJob(token,rid);}),true);footer.append(count,confirm);view.append(footer);
    const update=()=>{count.textContent='已选 '+selected.size+' 条';};update();
    function save(){const payload={selected:[...selected],revision:d.revision};draftDirty=true;saveCount++;note('正在保存选择…');confirm.disabled=true;
      pendingSelection=pendingSelection.catch(()=>{}).then(()=>api('/runs/'+rid+'/review',payload,'PUT')).then(()=>{if(token===epoch){note('选择已保存');if(saveCount===1)draftDirty=false;}}).catch(e=>{if(token===epoch)showError(e);throw e;}).finally(()=>{saveCount--;if(token===epoch)confirm.disabled=saveCount>0;});pendingSelection.catch(()=>{});}
    const draw=()=>{tabs.replaceChildren();for(const [key,label]of [['selected','推荐'],['pending','待定'],['dropped','已淘汰']]){const b=button(label+' '+d.groups.filter(g=>g.decision===key).length,()=>{tab=key;draw();});b.setAttribute('aria-selected',String(tab===key));tabs.append(b);}list.replaceChildren();
      for(const g of d.groups.filter(g=>g.decision===tab)){const row=$('li',undefined,'jam-item');const cb=$('input');cb.type='checkbox';cb.checked=selected.has(g.key);cb.disabled=!g.selectable;cb.setAttribute('aria-label',g.title);cb.onchange=()=>{cb.checked?selected.add(g.key):selected.delete(g.key);update();save();};
        const body=$('div',undefined,'jam-copy');const title=$('h2');const label=$('label',g.title);const id='jam-cb-'+d.groups.indexOf(g);cb.id=id;label.htmlFor=id;title.append(label);body.append(title);
        const detail=$('details');detail.append($('summary','查看依据'));if(g.reason)detail.append($('p',g.reason));for(const s of g.sources){const line=$('p');line.append(source(s));if(!s.available)line.append($('span',' · 正文未获取','jam-source-unavailable'));detail.append(line);}body.append(detail);if(!g.selectable)body.append($('p','正文未获取，暂不能入选','jam-source-unavailable'));row.append(cb,body);list.append(row);}
      if(!list.children.length)list.append($('li','暂无事件','jam-empty'));
    };draw();
    const state=await api('/runs');if(token!==epoch)return;if(state.job.status==='running'){confirm.disabled=true;list.querySelectorAll('input').forEach(x=>x.disabled=true);if(state.job.run_id===rid)waitJob(token,rid);else note('正在处理另一项任务，请稍后刷新。');}
  }
  async function draft(rid,token){
    const d=await api('/runs/'+rid+'/draft');if(token!==epoch)return;
    if(d.status==='published'){location.hash='#jam/read/'+rid;return;}
    frame('确认今日稿件',d.date+' · 草稿');
    const editor=$('textarea',undefined,'jam-editor');editor.value=d.text;editor.hidden=true;editor.setAttribute('aria-label','Agent竞对动态追踪正文');
    const cacheKey='mj-jam-draft-'+rid;
    try{const cached=JSON.parse(sessionStorage.getItem(cacheKey)||'null');if(cached&&cached.revision===d.revision&&cached.text!==d.text){editor.value=cached.text;draftDirty=true;note('已恢复未保存的修改');}}catch{}
    const preview=$('div',undefined,'jam-preview');
    function previewText(){preview.replaceChildren();for(const line of editor.value.split('\n')){if(!line.trim())continue;const heading=line.match(/^(#{1,6})\s+(.+)/);const n=$(heading?'h2':'p');if(/^\s+-/.test(line))n.style.paddingLeft=Math.min(line.search(/\S/),6)*10+'px';const text=(heading?heading[2]:line).replace(/^\s*-\s*/, '').replace(/\*\*/g,'');let start=0;for(const m of text.matchAll(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g)){n.append(document.createTextNode(text.slice(start,m.index)),source({label:m[1],url:m[2]}));start=m.index+m[0].length;}n.append(document.createTextNode(text.slice(start)));preview.append(n);}}
    previewText();const edit=button('编辑正文',()=>{editor.hidden=!editor.hidden;preview.hidden=!editor.hidden;edit.textContent=editor.hidden?'编辑正文':'预览正文';if(editor.hidden)previewText();else editor.focus();});
    const tools=$('div',undefined,'jam-line');tools.append($('span','Agent竞对动态追踪'),edit);view.append(tools,preview,editor);
    editor.oninput=()=>{draftDirty=true;note('有未保存的修改');try{sessionStorage.setItem(cacheKey,JSON.stringify({revision:d.revision,text:editor.value}));}catch{}};
    let rev=d.revision;const bar=$('div',undefined,'jam-actions');
    const clearCache=()=>{try{sessionStorage.removeItem(cacheKey);}catch{}};
    const save=button('保存草稿',()=>action(save,async()=>{const text=editor.value;const r=await api('/runs/'+rid+'/draft',{text,revision:rev},'PUT');rev=r.revision;d.revision=rev;draftDirty=editor.value!==text;if(!draftDirty)clearCache();note(draftDirty?'仍有未保存修改':'草稿已保存');}));
    const final=button('确认定稿 →',()=>action(final,async()=>{editor.disabled=true;save.disabled=true;edit.disabled=true;try{await api('/runs/'+rid+'/draft',{text:editor.value,revision:rev,finalize:true},'PUT');draftDirty=false;clearCache();waitJob(token,rid);}catch(e){editor.disabled=false;save.disabled=false;edit.disabled=false;throw e;}}),true);
    bar.append(save,final);view.append(bar);
    const state=await api('/runs');if(token!==epoch)return;
    if(state.job.status==='running'&&state.job.run_id===rid){editor.disabled=true;save.disabled=true;final.disabled=true;edit.disabled=true;waitJob(token,rid);}
    else if(state.job.status==='failed'&&state.job.run_id===rid)showError(Error(state.job.error));
  }

  async function render(){
    const token=++epoch;clearTimeout(timer);const match=location.hash.match(/^#jam(?:\/(review|draft|read)\/([\w-]+))?$/);
    view.hidden=!match;document.body.classList.toggle('jam-mode',!!match);if(!match)return;
    document.getElementById('home').hidden=true;document.getElementById('magazine').hidden=true;document.body.classList.remove('reader-mode');document.title='Agent竞对动态追踪 · 面筋';draftDirty=false;
    frame('来点果酱','正在载入…');window.scrollTo(0,0);
    try{if(match[1]==='review')await review(match[2],token);else if(match[1]==='draft')await draft(match[2],token);else await home(match[2],token);}catch(e){if(token===epoch)showError(e);}
  }
  document.addEventListener('click',e=>{if(e.target.closest('.jam-action,[data-action="jam"]')){e.preventDefault();e.stopImmediatePropagation();location.hash='#jam';}},true);
  window.addEventListener('beforeunload',e=>{if(draftDirty){e.preventDefault();e.returnValue='';}});
  window.addEventListener('hashchange',render);render();
})();
