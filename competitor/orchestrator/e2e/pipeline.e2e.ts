// 端到端自检（不属于 npm test）：用真实的 Pi 会话 + faux 模型，在一份已有的扫描数据上
// 跑完 prepare → check，trace 发往 Phoenix。不联网扫描，不消耗 token。
//
//   npx tsx orchestrator/e2e/pipeline.e2e.ts [runs/<已有运行>]
import { cpSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { createFauxCore, fauxAssistantMessage } from "@earendil-works/pi-ai";
import { ModelRuntime } from "@earendil-works/pi-coding-agent";

import { PiModelRunner } from "../src/pipeline/adapters.js";
import { DEFAULT_CONFIG } from "../src/pipeline/config.js";
import { Pipeline } from "../src/pipeline/pipeline.js";
import type { PipelineConfig, ReviewIO, ScannerClient, ScanSummary } from "../src/pipeline/types.js";
import { applyPhoenixDefaults, markRunnerInstrumented } from "../src/telemetry/pi-extension.js";
import { setupTracing } from "../src/telemetry/setup.js";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const source = resolve(root, process.argv[2] ?? "runs/2026-11-06_deb1e72a9a19");
const runDir = join(mkdtempSync(join(tmpdir(), "pipeline-e2e-")), basename(source));
cpSync(join(source, "scan.json"), join(runDir, "scan.json"), { recursive: true });
const scan = JSON.parse(readFileSync(join(runDir, "scan.json"), "utf8"));
writeFileSync(join(runDir, "state.next.json"), "{}");

const scanner: ScannerClient = {
  async scan(): Promise<ScanSummary> {
    return {
      scan_id: scan.scan_id,
      generated_at: scan.generated_at,
      window_hours: scan.window_hours,
      summary: scan.summary,
      unconfirmed_sources: scan.unconfirmed_sources ?? [],
      output_path: join(runDir, "scan.json"),
      run_dir: runDir,
      elapsed_seconds: 0,
    };
  },
  async commitState() {},
  async baseline() { return {}; },
};

const faux = createFauxCore({ provider: "faux", models: [{ id: "faux-model", maxTokens: 8000 }] });
const userText = (context: { messages: Array<{ role: string; content: unknown }> }) =>
  context.messages.filter((message) => message.role === "user").map((message) => JSON.stringify(message.content)).join("\n");
const systemSeen: string[] = [];
const remember = (context: { messages: Array<{ role: string; content: unknown; sections?: unknown }> }) => {
  systemSeen.push(JSON.stringify(context.messages.filter((message) => message.role === "system")).slice(0, 4000));
};
faux.setResponses([
  (context) => {
    remember(context as never);
    const ids = [...userText(context as never).matchAll(/(c_\d{4}) \|/g)].map((match) => match[1]);
    const examine = ids.filter((_, index) => index % 4 === 0);
    const drop = ids.filter((_, index) => index % 4 !== 0).map((id) => ({ id, reason_code: "OFF" }));
    return fauxAssistantMessage(`\`\`\`json\n${JSON.stringify({ examine, drop })}\n\`\`\``);
  },
  (context) => {
    remember(context as never);
    const ids = [...userText(context as never).matchAll(/### (c_\d{4})/g)].map((match) => match[1]);
    const judgments = ids.map((id, index) => index < 2
      ? { candidate_id: id, decision: "selected", category: "大模型公司", dynamic_type: "功能更新", cn_title: `事件 ${id} 的中文标题`, event_key: `E2E|${id}`, reason_code: "HIGH_PRIORITY", reason: "e2e" }
      : { candidate_id: id, decision: "dropped", reason_code: "OFF", reason: "e2e" });
    return fauxAssistantMessage(`\`\`\`json\n${JSON.stringify(judgments)}\n\`\`\``);
  },
  (context) => {
    remember(context as never);
    const urls = [...userText(context as never).matchAll(/URL：(https?:[^\\\s"]+)/g)].map((match) => match[1]);
    const date = new Date(scan.generated_at);
    const header = `${scan.generated_at.slice(0, 4)} 年 ${Number(scan.generated_at.slice(5, 7))} 月 ${Number(scan.generated_at.slice(8, 10))} 日Agent竞对动态追踪更新包括：`;
    void date;
    return fauxAssistantMessage(`${header}\n\n${urls.map((url, index) => `- 条目 ${index + 1}\n  - 正文（[source](${url})）`).join("\n")}\n`);
  },
]);

const agentDir = mkdtempSync(join(tmpdir(), "pi-agent-"));
const modelRuntime = await ModelRuntime.create({ agentDir } as never);
modelRuntime.registerProvider("faux", {
  api: faux.api as never,
  apiKey: "faux-key",
  baseUrl: "http://faux.invalid",
  streamSimple: faux.streamSimple as never,
  models: [{ id: "faux-model", name: "Faux", api: faux.api as never, reasoning: false, input: ["text"], cost: { input: 1, output: 2, cacheRead: 0, cacheWrite: 0 }, contextWindow: 200_000, maxTokens: 8000 }] as never,
});

markRunnerInstrumented();
process.env.OTEL_RESOURCE_ATTRIBUTES ??= "openinference.project.name=competitor-tracker-e2e";
applyPhoenixDefaults();
const tracing = setupTracing();

const fauxModel = { provider: "faux", model: "faux-model" };
const config: PipelineConfig = {
  ...DEFAULT_CONFIG,
  coverage: { warnBelow: 0.95, blockBelow: 0 },
  models: {
    triage: { ...fauxModel, thinking: "low" },
    judge: { ...fauxModel, thinking: "high" },
    write: { ...fauxModel, thinking: "high" },
  },
};
const answers = ["", "", ""];
const io: ReviewIO = { print: (text) => console.log(text), ask: async (question) => { console.log(`${question}${answers[0] ?? ""}`); return answers.shift() ?? ""; } };
const pipeline = new Pipeline({
  root,
  config,
  scanner,
  model: new PiModelRunner({ root, tracer: tracing.tracer, contentMaxBytes: 65_536, agentDir, modelRuntime }),
  io,
  interactive: true,
  tracer: tracing.tracer,
  phoenixProject: "competitor-tracker-e2e",
});
const store = await pipeline.run({});
await pipeline.finalize(store.dir);
await tracing.shutdown();

const manifest = JSON.parse(readFileSync(join(runDir, "manifest.json"), "utf8"));
console.log("\nstages:", Object.entries(manifest.stages).map(([name, record]) => `${name}=${(record as { status: string }).status}`).join(" "));
console.log("system prompt starts with:", systemSeen.map((text) => text.slice(0, 90)));
console.log("run dir:", runDir, "| session:", manifest.trace.session_id);
