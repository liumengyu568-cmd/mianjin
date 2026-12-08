/**
 * 竞对日报流水线入口。
 *
 *   npm run daily                     # 扫描 24 小时并一路跑到初稿（中途在终端做人工确认）
 *   npm run daily -- run 72           # 指定窗口
 *   npm run daily -- 2026-11-19       # 扫描指定日期（北京时间全天；也可写 11-19、11月19日）
 *   npm run daily -- resume [run]     # 从未完成的阶段继续（默认最近一次运行）
 *   npm run daily -- review [run]     # 只做/重做人工确认，然后继续
 *   npm run daily -- stage judge [run]  # 重跑某个阶段（之后的阶段会重置）
 *   npm run daily -- finalize [run]   # 改完 final.md 后：提交扫描基线，计算指标
 *   npm run daily -- status [run]     # 查看各阶段状态
 *   npm run daily -- baseline         # 首次使用：初始化扫描基线
 *
 * 选项：--date <日期> 同上；--force 覆盖率过低时仍继续；--until <stage> 跑到某阶段后停止。
 */
import { dirname, resolve } from "node:path";
import process from "node:process";
import { fileURLToPath, pathToFileURL } from "node:url";

import { PiModelRunner, PythonScannerClient, resolvePython, terminalIO } from "./pipeline/adapters.js";
import { loadConfig } from "./pipeline/config.js";
import { Pipeline } from "./pipeline/pipeline.js";
import { resolveRunDir, RunStore } from "./pipeline/run.js";
import { STAGES, type StageName } from "./pipeline/types.js";
import { applyPhoenixDefaults, markRunnerInstrumented } from "./telemetry/pi-extension.js";
import { setupTracing, type TracingHandle } from "./telemetry/setup.js";

export interface DailyArgs {
  command: "run" | "resume" | "review" | "stage" | "finalize" | "status" | "baseline";
  hours?: number;
  /** YYYY-MM-DD: scan that calendar day (Beijing time) instead of the last N hours. */
  date?: string;
  run?: string;
  stage?: StageName;
  force: boolean;
  until?: StageName;
}

function asStage(value: string | undefined): StageName {
  if (!value || !(STAGES as readonly string[]).includes(value)) {
    throw new Error(`阶段必须是：${STAGES.join(" / ")}`);
  }
  return value as StageName;
}

const DATE_FORMS = [
  /^(\d{4})-(\d{1,2})-(\d{1,2})$/,
  /^(\d{4})\/(\d{1,2})\/(\d{1,2})$/,
  /^(\d{4})年(\d{1,2})月(\d{1,2})日?$/,
  /^()(\d{1,2})-(\d{1,2})$/,
  /^()(\d{1,2})\/(\d{1,2})$/,
  /^()(\d{1,2})月(\d{1,2})日?$/,
];

function beijingToday(now: Date): string {
  return new Date(now.getTime() + 8 * 3_600_000).toISOString().slice(0, 10);
}

/** Parse "2026-11-19", "11-19", "11/19" or "11月19日" (year defaults to this year, Beijing time). */
export function parseTargetDate(value: string, now: Date = new Date()): string | undefined {
  const match = DATE_FORMS.map((form) => form.exec(value.trim())).find(Boolean);
  if (!match) return undefined;
  const today = beijingToday(now);
  const year = match[1] ? Number(match[1]) : Number(today.slice(0, 4));
  const month = Number(match[2]);
  const day = Number(match[3]);
  const iso = `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
  const parsed = new Date(`${iso}T00:00:00Z`);
  if (Number.isNaN(parsed.getTime()) || parsed.toISOString().slice(0, 10) !== iso) throw new Error(`不是有效日期：${value}`);
  if (iso > today) throw new Error(`${iso} 还没到，不能扫描未来的日期`);
  return iso;
}

export function parseDailyArgs(argv: string[], now: Date = new Date()): DailyArgs {
  const positional: string[] = [];
  let force = false;
  let until: StageName | undefined;
  let date: string | undefined;
  for (let index = 0; index < argv.length; index += 1) {
    const value = argv[index];
    if (value === "--force") force = true;
    else if (value === "--date") {
      const raw = argv[++index] ?? "";
      date = parseTargetDate(raw, now);
      if (!date) throw new Error(`无法识别的日期：${raw}（示例：2026-11-19、11-19、11月19日）`);
    }
    else if (value === "--until") until = asStage(argv[++index]);
    else if (value.startsWith("--")) throw new Error(`未知选项：${value}`);
    else positional.push(value);
  }
  const [first, second, third] = positional;
  const runArg = first === "run" ? second : first;
  const positionalDate = runArg !== undefined && !/^\d+$/.test(runArg) ? parseTargetDate(runArg, now) : undefined;
  if (positionalDate) {
    if (date && date !== positionalDate) throw new Error("日期只能指定一次");
    date = positionalDate;
  }
  if (first === undefined || positionalDate || /^\d+$/.test(first) || first === "run") {
    const raw = positionalDate ? undefined : runArg;
    const hours = raw === undefined ? undefined : Number(raw);
    if (hours !== undefined && (!Number.isInteger(hours) || hours < 1 || hours > 168)) throw new Error("小时数必须在 1 到 168 之间");
    if (hours !== undefined && date) throw new Error("指定日期时会扫描该日全天，不能同时指定小时数");
    return { command: "run", hours, force, until, ...(date ? { date } : {}) };
  }
  if (date) throw new Error("--date 只能用于新建扫描（npm run daily -- --date 2026-11-19）");
  switch (first) {
    case "resume":
    case "review":
    case "finalize":
    case "status":
      return { command: first, run: second, force, until };
    case "stage":
      return { command: "stage", stage: asStage(second), run: third, force, until };
    case "baseline":
      return { command: "baseline", hours: second ? Number(second) : undefined, force, until };
    default:
      throw new Error(`未知命令：${first}`);
  }
}

function printStatus(store: RunStore): void {
  console.log(`运行 ${store.id}（${store.dir}）`);
  for (const stage of STAGES) {
    const record = store.stage(stage);
    const usage = record.usage ? ` · ${record.usage.input_tokens} in / ${record.usage.output_tokens} out` : "";
    const seconds = record.seconds !== undefined ? ` · ${record.seconds}s` : "";
    console.log(`  ${record.status.padEnd(8)} ${stage}${seconds}${usage}${record.error ? `\n           ${record.error.split("\n")[0]}` : ""}`);
  }
  for (const warning of store.manifest.warnings) console.log(`  ⚠ ${warning}`);
}

async function main(): Promise<void> {
  const args = parseDailyArgs(process.argv.slice(2));
  const root = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
  const config = loadConfig(root);

  if (args.command === "status") {
    printStatus(RunStore.open(resolveRunDir(root, args.run)));
    return;
  }

  const scanner = new PythonScannerClient(root, resolvePython(root, config.scanner.python));
  if (args.command === "baseline") {
    console.log(JSON.stringify(await scanner.baseline(args.hours ?? config.windowHours), null, 2));
    return;
  }

  // The project's Pi tracing extension must stay idle: the pipeline instruments its own sessions.
  markRunnerInstrumented();
  let tracing: TracingHandle | undefined;
  try {
    applyPhoenixDefaults();
    tracing = setupTracing();
  } catch (error) {
    console.warn("[telemetry] 初始化失败，本次运行不记录 trace", error);
  }
  const io = terminalIO();
  const pipeline = new Pipeline({
    root,
    config,
    scanner,
    model: new PiModelRunner({ root, tracer: tracing?.tracer, contentMaxBytes: config.traceContentMaxBytes }),
    io,
    interactive: Boolean(process.stdin.isTTY),
    tracer: tracing?.tracer,
    phoenixProject: /openinference\.project\.name=([^,]+)/.exec(process.env.OTEL_RESOURCE_ATTRIBUTES ?? "")?.[1],
  });
  const options = { hours: args.hours, date: args.date, force: args.force, until: args.until };
  try {
    let store: RunStore;
    if (args.command === "run") store = await pipeline.run(options);
    else if (args.command === "resume") store = await pipeline.resume(args.run, options);
    else if (args.command === "review") store = await pipeline.rerunStage(args.run, "review", options).then(() => pipeline.resume(args.run, options));
    else if (args.command === "stage") store = await pipeline.rerunStage(args.run, args.stage!, options);
    else store = await pipeline.finalize(args.run);
    console.log("");
    printStatus(RunStore.open(store.dir));
  } finally {
    io.close();
    try {
      await tracing?.shutdown();
    } catch {
      // Phoenix 未启动时导出会失败，不影响日报本身。
    }
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch((error) => {
    console.error(error instanceof Error ? error.message : String(error));
    process.exitCode = 1;
  });
}
