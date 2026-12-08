/** Web worker: explicit review submission, then generation; explicit finalization. */
import { readFileSync, existsSync } from 'node:fs';
import { dirname, resolve, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { Pipeline } from './pipeline/pipeline.js';
import { PythonScannerClient, resolvePython } from './pipeline/adapters.js';
import { loadConfig } from './pipeline/config.js';
import { RunStore } from './pipeline/run.js';
import { emptyUsage, type ModelRunner, type ModelRequest, type ReviewDocument, type DecisionsDocument, type ScannerClient } from './pipeline/types.js';
import { checkDraft } from './pipeline/stages/check.js';
import { writerEvents } from './pipeline/stages/write.js';
import { parseFinalMarkdown } from './pipeline/stages/news.js';

class WebModel implements ModelRunner {
  async complete(req: ModelRequest) {
    const key=process.env.LLM_API_KEY;
    if(!key)throw Error('未配置模型 API Key，请在 mianjin/.env 中配置 LLM_API_KEY');
    const model=process.env['JAM_'+req.stage.toUpperCase()+'_MODEL'] || req.config.model || process.env.JAM_LLM_MODEL || process.env.LLM_MODEL || 'deepseek-chat';
    const base=(process.env.JAM_LLM_BASE_URL || process.env.LLM_BASE_URL || 'https://api.deepseek.com/v1').replace(/\/$/,'');
    const response=await fetch(base+'/chat/completions',{
      method:'POST',headers:{'Authorization':`Bearer ${key}`,'Content-Type':'application/json'},
      body:JSON.stringify({model,messages:[{role:'system',content:req.system},{role:'user',content:req.user}],stream:false}),
      signal:AbortSignal.timeout(600000),
    });
    if(!response.ok)throw Error(`模型请求失败（HTTP ${response.status}），请检查模型配置或额度`);
    const data=await response.json() as {choices?:Array<{message?:{content?:string},finish_reason?:string}>,usage?:{prompt_tokens?:number,completion_tokens?:number}};
    const text=data.choices?.[0]?.message?.content;
    if(!text)throw Error('模型没有返回正文');
    if(data.choices?.[0]?.finish_reason==='length')throw Error('模型输出被截断，请调整模型配置后重试');
    return {text,model,usage:{...emptyUsage(),input_tokens:data.usage?.prompt_tokens||0,output_tokens:data.usage?.completion_tokens||0,model_calls:1}};
  }
}

export async function runWeb(command:string, rid:string|undefined, root:string, overrides:{model?:ModelRunner,scanner?:ScannerClient}={}){
  const config=loadConfig(root);
  const scanner=overrides.scanner ?? new PythonScannerClient(root,resolvePython(root,config.scanner.python));
  const pipeline=new Pipeline({root,config,scanner,model:overrides.model ?? new WebModel(),interactive:false,
    io:{print:console.log,ask:async()=>{throw Error('网页任务不应进入终端确认');}}});
  let store:RunStore;
  if(command==='baseline'){
    if(existsSync(join(root,'state/state.json')))throw Error('扫描基线已存在，无需重新初始化');
    await scanner.baseline(config.windowHours);return;
  }
  if(command==='scan'){
    if(!existsSync(join(root,'state/state.json')))throw Error('请先初始化扫描基线');
    store=await pipeline.run();
  }else{
    if(!rid||!/^\d{4}-\d{2}-\d{2}_[\w-]+$/.test(rid))throw Error('无效的运行编号');
    store=RunStore.open(join(root,'runs',rid));
    if(command==='review'){
      if(store.stage('assemble').status!=='done'||store.stage('review').status==='done')throw Error('这轮筛选已经提交或尚未完成');
      const review=JSON.parse(readFileSync(join(store.dir,'review.submission.json'),'utf8')) as ReviewDocument;
      store.write('review',review);
      store.updateStage('review',{status:'done',finished_at:new Date().toISOString(),notes:['网页人工确认']});
      store=await pipeline.resume(rid);
    }else if(command==='resume'){
      store=await pipeline.resume(rid,{force:process.argv.includes('--force')});
    }else if(command==='finalize'){
      const scan=store.read<{items?:Array<{url:string,page_content?:string,content_status?:string}>}>('scan');
      const events=writerEvents(store.read<DecisionsDocument>('decisions'),store.read<ReviewDocument>('review'),scan.items||[],config.writerContentMaxChars);
      const text=readFileSync(store.path('final'),'utf8');
      const checks=checkDraft(text,events);
      const parsed=parseFinalMarkdown(text);
      if(events.length&&!parsed.items.length)throw Error('稿件格式无法生成日报，请保留事件标题前的 - 【功能更新】等标记');
      if(parsed.date!==store.manifest.date)throw Error('稿件首行日期与本期日期不一致');
      store.write('checks',checks);
      if(!checks.passed)throw Error(checks.items.filter(x=>!x.passed).flatMap(x=>x.details).join('\n'));
      store=await pipeline.finalize(rid);
      if(!existsSync(join(store.dir,'news.json')))throw Error('定稿数据未导出，请重试');
    }else throw Error('未知操作');
  }
  const failed=Object.entries(store.manifest.stages).find(([,s])=>s?.status==='failed'||s?.status==='blocked');
  if(failed)throw Error(failed[1]?.error||`${failed[0]} 未完成`);
  console.log(JSON.stringify({run_id:store.id}));
}
if(process.argv[1] && resolve(process.argv[1])===fileURLToPath(import.meta.url)) runWeb(process.argv[2],process.argv[3],resolve(dirname(fileURLToPath(import.meta.url)),'../..')).catch(error=>{console.error(error instanceof Error?error.message:String(error));process.exitCode=1;});
