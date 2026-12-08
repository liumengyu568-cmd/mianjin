import assert from 'node:assert/strict';
import test from 'node:test';
import {mkdtempSync,mkdirSync,cpSync,writeFileSync,readFileSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {runWeb} from '../src/web.js';
import {emptyUsage,type ModelRunner,type ScannerClient} from '../src/pipeline/types.js';

const rid='2026-12-03_test';
const good='2026 年 12 月 3 日Agent竞对动态追踪更新包括：\n\n## 通用 Agent\n### 示例\n- 【功能更新】示例新增知识检索\n  - 现在可以检索团队资料。（[官方来源](https://example.test/news)）\n';
function fixture(){
 const root=mkdtempSync(join(tmpdir(),'mianjin-jam-'));const dir=join(root,'runs',rid);mkdirSync(dir,{recursive:true});
 cpSync(resolve('.agents'),join(root,'.agents'),{recursive:true});
 const json=(name:string,value:unknown)=>writeFileSync(join(dir,name+'.json'),JSON.stringify(value));
 json('manifest',{run_id:rid,date:'2026-12-03',target_date:'2026-12-03',versions:{},warnings:[],models:{},trace:{},stages:Object.fromEntries(['scan','prepare','triage','judge','assemble'].map(k=>[k,{status:'done'}]))});
 json('scan',{items:[{url:'https://example.test/news',content_status:'success',page_content:'A genuine full article.'}]});
 json('decisions',{summary:{candidates:1,selected_events:1},decisions:[{candidate_id:'a',event_key:'event',decision:'selected',category:'通用 Agent',dynamic_type:'功能更新',cn_title:'示例新增知识检索',title:'Feature',url:'https://example.test/news'}]});
 json('review.submission',{run_id:rid,events:[{event_key:'event',candidate_ids:['a'],agent:'selected',human:'keep'}],missed_check:'none'});
 let calls=0;const model:ModelRunner={complete:async()=>{calls++;return {text:good,model:'fake',usage:{...emptyUsage(),output_tokens:500,model_calls:1}};}};
 const scanner:ScannerClient={scan:async()=>{throw Error('test must not scan');},baseline:async()=>{throw Error('test must not baseline');},commitState:async()=>{throw Error('dated run must not commit baseline');}};
 return {root,dir,json,model,scanner,calls:()=>calls};
}
test('web pauses before review, generates only after confirmation, and publishes only after valid finalization',async()=>{
 const f=fixture();try{
  await runWeb('resume',rid,f.root,f);assert.equal(f.calls(),0);
  await runWeb('review',rid,f.root,f);assert.equal(f.calls(),1);
  let m=JSON.parse(readFileSync(join(f.dir,'manifest.json'),'utf8'));assert.equal(m.stages.review.status,'done');assert.notEqual(m.stages.finalize?.status,'done');
  await assert.rejects(()=>runWeb('review',rid,f.root,f),/已经提交/);assert.equal(f.calls(),1);
  writeFileSync(join(f.dir,'final.md'),good.replace('https://example.test/news','https://unread.test/fake'));
  await assert.rejects(()=>runWeb('finalize',rid,f.root,f),/不在本次信源/);
  m=JSON.parse(readFileSync(join(f.dir,'manifest.json'),'utf8'));assert.notEqual(m.stages.finalize?.status,'done');
  writeFileSync(join(f.dir,'final.md'),good);await runWeb('finalize',rid,f.root,f);
  m=JSON.parse(readFileSync(join(f.dir,'manifest.json'),'utf8'));assert.equal(m.stages.finalize.status,'done');
  const news=JSON.parse(readFileSync(join(f.dir,'news.json'),'utf8'));assert.equal(news.items.length,1);assert.match(news.heading,/Agent竞对动态追踪/);
 }finally{rmSync(f.root,{recursive:true,force:true});}
});
test('zero confirmed events still produce a dated, finalizable empty issue',async()=>{
 const f=fixture();try{
  f.json('review.submission',{run_id:rid,events:[{event_key:'event',candidate_ids:['a'],agent:'selected',human:'drop'}],missed_check:'none'});
  await runWeb('review',rid,f.root,f);assert.equal(f.calls(),0);
  await runWeb('finalize',rid,f.root,f);
  assert.equal(JSON.parse(readFileSync(join(f.dir,'news.json'),'utf8')).items.length,0);
 }finally{rmSync(f.root,{recursive:true,force:true});}
});
