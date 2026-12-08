import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const source=name=>readFileSync(new URL('../'+name,import.meta.url),'utf8');

test('empty and whitespace searches enter library without an API request',()=>{
  for(const value of ['', ' \n ']){
    let submit;
    const location={hash:'#home'};
    const nodes={'search-form':{addEventListener:(_,fn)=>submit=fn},query:{value}};
    vm.runInNewContext(source('web_bridge/ask.js'),{
      location,window:{addEventListener(){}},setTimeout(){},
      document:{getElementById:id=>nodes[id],addEventListener(){}},
      fetch(){assert.fail('Empty input must not create an ask');},
    });
    let prevented=false,stopped=false;
    submit({preventDefault(){prevented=true;},stopImmediatePropagation(){stopped=true;}});
    assert.equal(location.hash,'library');assert.ok(prevented&&stopped);
  }
  const html=source('web/index.template.html');
  assert.doesNotMatch(html.match(/<textarea id="query"[^>]*>/)[0],/required/);
  assert.match(html, /id="lever" type="button"/);
  assert.match(html, /class="library-knob" href="#library"/);
});

test('built-in company additions sync; overlapping polls and hidden tabs do not fetch',async()=>{
  const first={companies:[{id:'baidu',name:'百度'}],posts:{baidu:[]}};
  let next=structuredClone(first),tick,resolveFetch,fetches=0,updates=0;
  const document={hidden:false,getElementById:()=>({textContent:JSON.stringify(first)}),addEventListener(){},dispatchEvent(){}};
  vm.runInNewContext(source('web_bridge/content-sync.js'),{
    document,Event:class {},window:{MianjinContent:{update(data){updates++;assert.equal(data.posts.baidu.length,1);}},addEventListener(){}},
    setInterval(fn){tick=fn;},fetch(){fetches++;return new Promise(r=>{resolveFetch=()=>r({ok:true,json:async()=>next});});},
  });
  await tick();assert.equal(fetches,1);resolveFetch();
  await new Promise(r=>setImmediate(r));assert.equal(updates,0);
  next.posts.baidu.push({id:'new-post'});
  const poll=tick();resolveFetch();await poll;assert.equal(updates,1);
  document.hidden=true;await tick();assert.equal(fetches,2);
});

test('content refresh updates data but does not rerender the active reader',()=>{
  const html=source('web/index.template.html');
  const snippet=html.slice(html.indexOf('window.MianjinContent='),html.indexOf('const companies=()=>'));
  for(const view of ['post','library','company']){
    let routes=0;const content={},data={};
    const context={content,routeState:{view},$:()=>data,route(){routes++;},window:{scrollY:30,scrollTo(){}}};
    vm.runInNewContext(snippet,context);
    context.window.MianjinContent.update({companies:[],posts:{baidu:[{id:'fresh'}]}});
    assert.equal(content.posts.baidu[0].id,'fresh');assert.equal(routes,view==='post'?0:1);
  }
});
