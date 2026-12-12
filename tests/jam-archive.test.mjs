import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';
const source=readFileSync(new URL('../web_bridge/jam.js',import.meta.url),'utf8');
const loader=source.slice(source.indexOf('  async function loadArchive()'),source.indexOf('  async function render()'));
function load(fetch){const context={fetch};vm.createContext(context);vm.runInContext(loader,context);return context.loadArchive();}
test('new archive endpoint needs only one request',async()=>{
  const paths=[];const data={items:[{title:'existing'}]};
  assert.equal(await load(async path=>{paths.push(path);return {ok:true,json:async()=>data};}),data);
  assert.deepEqual(paths,['/api/jam/archive']);
});
test('old running server fallback reads published editions only',async()=>{
  const paths=[];
  const result=await load(async path=>{
    paths.push(path);
    if(path.endsWith('/archive'))return {ok:false,status:404};
    const data=path.endsWith('/runs')?{runs:[{id:'draft',status:'draft'},{id:'old',date:'2026-11-24',status:'published'},{id:'new',date:'2026-12-06',status:'published'}]}:{items:[{title:path,company:'OpenAI'}]};
    return {ok:true,json:async()=>data};
  });
  assert.equal(result.items.length,2);
  assert.equal(result.items[0].date,'2026-12-06');
  assert.ok(paths.every(path=>!path.includes('draft')));
});
test('server errors are surfaced rather than silently falling back',async()=>{
  await assert.rejects(load(async()=>({ok:false,status:500})),/HTTP 500/);
});

const classifier=source.slice(source.indexOf('  function companiesFor('),source.indexOf('  async function loadArchive()'));
function classify(item){const context={URL,item};vm.createContext(context);vm.runInContext(classifier,context);return Array.from(context.companiesFor(item));}
test('industry news missing headings is classified from company and product names',()=>{
  for(const [title,company] of [['Anthropic IPO 前获多家基金大额押注','Anthropic'],['OpenAI 首席科学家提出衡量指标','OpenAI'],['Claude 新增功能','Anthropic'],['ChatGPT 推出更新','OpenAI'],['Codex 更新','OpenAI']]){
    assert.deepEqual(classify({company:'其他',title}),[company]);
  }
});
test('joint statements belong to both companies; comparison keeps the subject',()=>{
  assert.deepEqual(classify({title:'OpenAI 与 Anthropic 发布联合声明'}),['OpenAI','Anthropic']);
  assert.deepEqual(classify({title:'Anthropic 的 Claude 与 OpenAI 产品对比'}),['Anthropic']);
  assert.deepEqual(classify({company:'Google',title:'Gemini 与 ChatGPT 对比'}),['Google']);
});
test('official sources provide fallback; third-party mentions and spoof domains do not',()=>{
  assert.deepEqual(classify({title:'新功能发布',links:[{url:'https://x.com/claudeai/status/123'}]}),['Anthropic']);
  assert.deepEqual(classify({title:'新功能发布',links:[{url:'https://openai.com/index/update'}]}),['OpenAI']);
  assert.deepEqual(classify({title:'行业动态',summary:'OpenAI Claude',links:[{url:'https://openai.com.evil.test/'}]}),['其他']);
});
test('Other sorts last in company filters and groups',()=>{
  const context={};vm.createContext(context);vm.runInContext(classifier,context);
  const sorted=vm.runInContext("['其他','OpenAI','Anthropic','Google'].sort(companyOrder)",context);
  assert.equal(sorted.at(-1),'其他');
});
