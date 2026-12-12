/* Public competitor archive. Production workflows live at /admin/jam. */
(() => {
  'use strict';
  const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
  const link=(text,href)=>{const a=el('a',text);a.href=href;return a;};
  const view=el('section',undefined,'jam');view.id='jam-view';view.hidden=true;document.getElementById('app').append(view);
  let epoch=0;
  function source(s){try{const u=new URL(s.url);if(!['https:','http:'].includes(u.protocol))return null;}catch{return null;}const a=link((s.label||'来源')+' ↗',s.url);a.target='_blank';a.rel='noopener noreferrer';return a;}
  function companiesFor(item){
    const canonical=value=>({openai:'OpenAI',anthropic:'Anthropic',claude:'Anthropic',chatgpt:'OpenAI',codex:'OpenAI'})[String(value).trim().toLowerCase()]||String(value).trim();
    const explicit=canonical(item.company||'');
    const known=explicit&&!['其他','其它','未知','未分类'].includes(explicit);
    const title=String(item.title||'');
    const names=[];
    if(/\b(?:openai|chatgpt|codex|gpt(?:[- ]?\d[\w.-]*)?)\b/i.test(title))names.push('OpenAI');
    if(/\b(?:anthropic|claude)\b/i.test(title))names.push('Anthropic');
    // Explicit company headings take precedence. Only a joint announcement
    // gets multiple groups, so comparisons do not duplicate unrelated news.
    if(names.length>1&&/联合|共同|合作|携手|joint|partnership/i.test(title))return [...new Set([...(known?[explicit]:[]),...names])];
    if(known)return [explicit];
    if(names.length===1)return names;
    if(names.length>1){
      const subject=title.match(/^(?:【[^】]*】\s*)?(OpenAI|Anthropic|ChatGPT|Codex|Claude)\b/i);
      if(subject)return [canonical(subject[1])];
    }
    const owners=new Set();
    for(const source of item.links||[]){
      try{
        const url=new URL(source.url),host=url.hostname.toLowerCase().replace(/^www\./,'');
        if(host==='openai.com'||host.endsWith('.openai.com')||host==='chatgpt.com')owners.add('OpenAI');
        if(['anthropic.com','claude.com','claude.ai'].some(domain=>host===domain||host.endsWith('.'+domain)))owners.add('Anthropic');
        if(['x.com','twitter.com'].includes(host)){
          const account=url.pathname.split('/')[1].toLowerCase();
          if(account==='openai')owners.add('OpenAI');
          if(['anthropicai','claudeai'].includes(account))owners.add('Anthropic');
        }
      }catch{}
    }
    return owners.size===1?[...owners]:['其他'];
  }
  const companyOrder=(a,b)=>a==='其他'?(b==='其他'?0:1):b==='其他'?-1:a.localeCompare(b,'zh-CN');
  async function loadArchive(){
    const get=async path=>{
      const response=await fetch('/api/jam'+path);
      if(!response.ok)throw Error(`竞对内容加载失败（HTTP ${response.status}），请重试。`);
      return response.json();
    };
    const response=await fetch('/api/jam/archive');
    if(response.ok)return response.json();
    if(response.status!==404)throw Error(`竞对内容加载失败（HTTP ${response.status}），请重试。`);
    // Older running servers do not know the archive route until restarted.
    // Use their existing read-only endpoints, and never include drafts.
    const listing=await get('/runs');
    const published=(listing.runs||[]).filter(run=>run.status==='published');
    const editions=await Promise.all(published.map(async run=>{
      const news=await get('/runs/'+encodeURIComponent(run.id)+'/news');
      return (news.items||[]).map(item=>({...item,run_id:run.id,
        date:item.date||run.date,company:(item.company||'其他').trim()||'其他'}));
    }));
    return {items:editions.flat().sort((a,b)=>b.date.localeCompare(a.date))};
  }
  async function render(){
    const token=++epoch,active=/^#jam(?:\/|$)/.test(location.hash);
    view.hidden=!active;document.body.classList.toggle('jam-mode',active);if(!active)return;
    document.getElementById('home').hidden=true;document.getElementById('magazine').hidden=true;document.body.classList.remove('reader-mode');document.title='Agent竞对动态追踪 · 面筋';
    view.replaceChildren();const mast=el('header',undefined,'jam-mast');mast.append(link('面筋','#home'),el('span','来点果酱'));view.append(mast);
    const nav=el('nav',undefined,'jam-nav');nav.append(link('← 返回面经库','#library'));view.append(nav);
    const hero=el('header',undefined,'jam-hero'),words=el('div');words.append(el('p','按公司 · 按时间'),el('h1','Agent竞对动态追踪'));const jar=el('img');jar.src='/fe-assets/jam.png';jar.alt='';hero.append(words,jar);view.append(hero);
    const status=el('p','正在载入…','jam-notice');status.setAttribute('role','status');view.append(status);
    try{
      const data=await loadArchive();if(token!==epoch)return;
      const items=(data.items||[]).map(item=>({...item,companies:companiesFor(item)}));status.textContent='';
      const filters=el('div',undefined,'jam-archive-filters'),company=el('select'),date=el('select');
      const add=(select,value,label)=>{const o=el('option',label);o.value=value;select.append(o);};
      add(company,'','全部公司');for(const c of [...new Set(items.flatMap(x=>x.companies))].sort(companyOrder))add(company,c,c);
      const params=new URLSearchParams(location.hash.split('?')[1]||'');company.value=params.get('company')||'';if(company.selectedIndex<0)company.value='';
      const companyLabel=el('label','公司 '),dateLabel=el('label','日期 ');companyLabel.append(company);dateLabel.append(date);filters.append(companyLabel,dateLabel);view.append(filters);
      const content=el('div');view.append(content);
      function dates(){date.replaceChildren();add(date,'','全部日期');for(const d of [...new Set(items.filter(x=>!company.value||x.companies.includes(company.value)).map(x=>x.date))].sort().reverse())add(date,d,d);}
      dates();date.value=params.get('date')||'';if(date.selectedIndex<0)date.value='';
      function draw(){
        content.replaceChildren();const selected=items.filter(x=>(!company.value||x.companies.includes(company.value))&&(!date.value||x.date===date.value));
        status.textContent=`共 ${selected.length} 条竞对动态`;
        if(!selected.length){content.append(el('p','暂无已定稿的竞对动态。','jam-empty'));return;}
        const groups=new Map();for(const item of selected){for(const name of item.companies){if(company.value&&name!==company.value)continue;if(!groups.has(name))groups.set(name,[]);groups.get(name).push(item);}}
        for(const [name,entries] of [...groups].sort(([a],[b])=>companyOrder(a,b))){const section=el('section',undefined,'jam-company-section');section.append(el('h2',name,'jam-company-title'));
          entries.sort((a,b)=>b.date.localeCompare(a.date));let previous='',list;
          for(const item of entries){if(item.date!==previous){previous=item.date;section.append(el('h3',item.date,'jam-date-title'));list=el('ul',undefined,'jam-list');section.append(list);}
            const row=el('li',undefined,'jam-archive-item'),body=el('div',undefined,'jam-copy');body.append(el('h2',(item.tag?'【'+item.tag+'】':'')+item.title),el('p',item.summary));if(item.perspective)body.append(el('p',item.perspective));for(const s of item.links||[]){const a=source(s);if(a)body.append(a);}row.append(body);list.append(row);
          }content.append(section);
        }
      }
      function update(){const query=new URLSearchParams();if(company.value)query.set('company',company.value);if(date.value)query.set('date',date.value);history.replaceState(null,'','#jam'+(query.size?'/archive?'+query:''));draw();}
      company.onchange=()=>{dates();update();};date.onchange=update;draw();
    }catch(e){if(token===epoch){status.className='jam-notice jam-error';status.textContent=e.message;const retry=el('button','重新加载','jam-text-button');retry.onclick=render;view.append(retry);}}
  }
  document.addEventListener('click',e=>{if(e.target.closest('.jam-action,[data-action="jam"]')){e.preventDefault();e.stopImmediatePropagation();location.hash='#jam';}},true);
  window.addEventListener('hashchange',render);render();
})();
