import { copyFileSync, existsSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

import { context, SpanKind, SpanStatusCode, trace, type Context, type Span, type Tracer } from "@opentelemetry/api";

import { resolvePython, runPython } from "./adapters.js";
import { fileVersions, VERSIONED_FILES } from "./config.js";
import { indexLine, judgePrompt, triagePrompt, writerPrompt } from "./prompts.js";
import { FILES, resolveRunDir, RunStore } from "./run.js";
import { assembleDecisions, parseJudgments } from "./stages/assemble.js";
import { checkDraft, validateWriterOutput, type ChecksDocument } from "./stages/check.js";
import { coverageReport, describeCoverage, type CoverageReport } from "./stages/coverage.js";
import { computeMetrics } from "./stages/metrics.js";
import { exportNews } from "./stages/news.js";
import { runReview } from "./stages/review.js";
import { parseTriage, type TriageResult } from "./stages/triage.js";
import { writerEvents } from "./stages/write.js";
import {
  addUsage,
  emptyUsage,
  STAGES,
  type CandidatesDocument,
  type DecisionsDocument,
  type Judgment,
  type ModelRunner,
  type PipelineConfig,
  type ReviewDocument,
  type ReviewIO,
  type ScannerClient,
  type StageName,
  type StageUsage,
} from "./types.js";

export class StageBlocked extends Error {}

/** Which versioned files each stage depends on; recorded per stage so reruns stay comparable. */
const STAGE_VERSIONS: Partial<Record<StageName, Array<keyof typeof VERSIONED_FILES>>> = {
  prepare: ["prepare_script"],
  triage: ["selection_rules", "pipeline_prompts", "pipeline_config"],
  judge: ["selection_rules", "classifier_examples", "pipeline_prompts", "pipeline_config"],
  write: ["writing_skill", "style_guide", "editorial_profile", "source_policy", "technical_accuracy", "pipeline_prompts"],
};

export interface PipelineDeps {
  root: string;
  config: PipelineConfig;
  scanner: ScannerClient;
  model: ModelRunner;
  io: ReviewIO;
  /** False when stdin is not a terminal: the pipeline stops before the review stage. */
  interactive: boolean;
  tracer?: Tracer;
  phoenixProject?: string;
}

export interface RunOptions {
  hours?: number;
  /** Scan this calendar day (YYYY-MM-DD, Beijing time) instead of the last `hours`. */
  date?: string;
  force?: boolean;
  /** Stop after this stage (inclusive). */
  until?: StageName;
}

interface StageContext {
  span: Span;
  parent: Context;
  usage: StageUsage;
  notes: string[];
}

export class Pipeline {
  private readonly tracer: Tracer;

  constructor(private readonly deps: PipelineDeps) {
    this.tracer = deps.tracer ?? trace.getTracer("competitor-tracker-pipeline", "0.1.0");
  }

  private print(text: string): void {
    this.deps.io.print(text);
  }

  // ------------------------------------------------------------ public commands

  /** Scan, then run every stage up to the draft (stops for review when not interactive). */
  async run(options: RunOptions = {}): Promise<RunStore> {
    const hours = options.hours ?? this.deps.config.windowHours;
    this.print(options.date ? `扫描 ${options.date} 全天（北京时间 00:00–24:00）……` : `扫描最近 ${hours} 小时……`);
    const started = Date.now();
    const span = this.stageSpan("scan", undefined, { "app.window_hours": hours, ...(options.date ? { "app.target_date": options.date } : {}) });
    let store: RunStore;
    try {
      const scan = await this.deps.scanner.scan(hours, this.deps.config.scanner.headless, options.date);
      store = RunStore.create(this.deps.root, scan, this.deps.config, this.deps.phoenixProject ?? "competitor-tracker");
      span.setAttributes(this.runAttributes(store, "scan"));
      const report = coverageReport(scan, this.deps.config);
      store.write("coverage", report);
      span.setAttributes({ "app.scan.coverage": report.coverage, "app.scan.failed_sources": report.unconfirmed });
      store.updateStage("scan", {
        status: "done",
        started_at: new Date(started).toISOString(),
        finished_at: new Date().toISOString(),
        seconds: Math.round((Date.now() - started) / 100) / 10,
        trace_id: span.spanContext().traceId,
        notes: [describeCoverage(report)],
      });
      this.print(`运行目录：${store.dir}\n${describeCoverage(report)}`);
      span.setStatus({ code: SpanStatusCode.OK });
    } catch (error) {
      span.recordException(error as Error);
      span.setStatus({ code: SpanStatusCode.ERROR, message: (error as Error).message });
      throw error;
    } finally {
      span.end();
    }
    await this.continueRun(store, options);
    return store;
  }

  async resume(runRef: string | undefined, options: RunOptions = {}): Promise<RunStore> {
    const store = RunStore.open(resolveRunDir(this.deps.root, runRef));
    await this.continueRun(store, options);
    return store;
  }

  /** Re-run one stage; later stages are reset to pending because they depend on it. */
  async rerunStage(runRef: string | undefined, stage: StageName, options: RunOptions = {}): Promise<RunStore> {
    const store = RunStore.open(resolveRunDir(this.deps.root, runRef));
    if (stage === "scan") throw new Error("扫描不能在已有运行上重跑，请用 run 新建一次运行");
    for (const later of STAGES.slice(STAGES.indexOf(stage) + 1)) {
      if (store.stage(later).status === "done") store.updateStage(later, { status: "pending" });
    }
    await this.executeStage(store, stage, options);
    return store;
  }

  async finalize(runRef: string | undefined): Promise<RunStore> {
    const store = RunStore.open(resolveRunDir(this.deps.root, runRef));
    const blocking = STAGES.slice(0, STAGES.indexOf("finalize")).filter((stage) => store.stage(stage).status !== "done");
    if (blocking.length) throw new Error(`还有阶段未完成：${blocking.join("、")}；请先运行 resume`);
    await this.executeStage(store, "finalize", {});
    return store;
  }

  // ------------------------------------------------------------ stage driver

  private async continueRun(store: RunStore, options: RunOptions): Promise<void> {
    for (;;) {
      const stage = store.nextStage();
      if (!stage || stage === "finalize") break;
      if (stage === "review" && !this.deps.interactive) {
        this.print(`\n已生成筛选结果，需要人工确认。在终端运行：npm run daily -- review ${store.id}`);
        return;
      }
      const ok = await this.executeStage(store, stage, options);
      if (!ok) return;
      if (options.until === stage) return;
    }
    if (store.stage("check").status === "done" && store.stage("finalize").status !== "done") {
      const checks = store.has("checks") ? store.read<ChecksDocument>("checks") : undefined;
      if (checks && !checks.passed) {
        const failed = checks.items.filter((item) => !item.passed).map((item) => item.name).join("、");
        this.print(
          `\n初稿已生成，但交付前检查未通过（${failed}）：${store.path("draft")}\n先在 ${store.path("final")} 中修正这些问题，确认无误后再运行：npm run daily -- finalize ${store.id}`,
        );
      } else {
        this.print(
          `\n初稿已生成：${store.path("draft")}\n请在 ${store.path("final")} 中修改定稿，然后运行：npm run daily -- finalize ${store.id}`,
        );
      }
    }
  }

  private async executeStage(store: RunStore, stage: StageName, options: RunOptions): Promise<boolean> {
    if (stage === "scan") throw new Error("scan 由 run 命令执行");
    const started = Date.now();
    const span = this.stageSpan(stage, store);
    const stageContext: StageContext = {
      span,
      parent: trace.setSpan(context.active(), span),
      usage: emptyUsage(),
      notes: [],
    };
    const versions = Object.fromEntries(
      (STAGE_VERSIONS[stage] ?? []).map((name) => [name, fileVersions(this.deps.root)[name]]),
    );
    if (Object.keys(versions).length) span.setAttributes(Object.fromEntries(Object.entries(versions).map(([k, v]) => [`app.version.${k}`, v])));
    store.updateStage(stage, { status: "running", started_at: new Date(started).toISOString(), error: undefined });
    this.print(`\n▶ ${stage}`);
    try {
      await this.stageBody(store, stage, stageContext, options);
      span.setStatus({ code: SpanStatusCode.OK });
      store.updateStage(stage, {
        status: "done",
        finished_at: new Date().toISOString(),
        seconds: Math.round((Date.now() - started) / 100) / 10,
        trace_id: span.spanContext().traceId,
        ...(stageContext.usage.model_calls ? { usage: stageContext.usage } : {}),
        ...(Object.keys(versions).length ? { versions } : {}),
        notes: stageContext.notes,
      });
      for (const note of stageContext.notes) this.print(`  ${note}`);
      return true;
    } catch (error) {
      const message = (error as Error).message;
      const blocked = error instanceof StageBlocked;
      span.setStatus({ code: SpanStatusCode.ERROR, message });
      if (!blocked) span.recordException(error as Error);
      store.updateStage(stage, {
        status: blocked ? "blocked" : "failed",
        finished_at: new Date().toISOString(),
        seconds: Math.round((Date.now() - started) / 100) / 10,
        trace_id: span.spanContext().traceId,
        error: message,
        ...(stageContext.usage.model_calls ? { usage: stageContext.usage } : {}),
      });
      this.print(`✗ ${stage}${blocked ? " 已暂停" : " 失败"}：${message}`);
      this.print(`  修复后运行：npm run daily -- resume ${store.id}${blocked ? " --force" : ""}`);
      return false;
    } finally {
      span.end();
    }
  }

  private async stageBody(store: RunStore, stage: StageName, ctx: StageContext, options: RunOptions): Promise<void> {
    switch (stage) {
      case "prepare":
        return this.prepare(store, ctx, options);
      case "triage":
        return this.triage(store, ctx);
      case "judge":
        return this.judge(store, ctx);
      case "assemble":
        return this.assemble(store, ctx);
      case "review":
        return this.review(store, ctx);
      case "write":
        return this.write(store, ctx);
      case "check":
        return this.check(store, ctx);
      case "finalize":
        return this.finalizeStage(store, ctx);
      default:
        throw new Error(`未知阶段 ${stage}`);
    }
  }

  // ------------------------------------------------------------ stages

  private async prepare(store: RunStore, ctx: StageContext, options: RunOptions): Promise<void> {
    const coverage = store.read<CoverageReport>("coverage");
    if (coverage.level === "block" && !options.force) {
      throw new StageBlocked(
        `${describeCoverage(coverage)}\n  覆盖率低于 ${Math.round(this.deps.config.coverage.blockBelow * 100)}%，先排查扫描问题；确认要继续时加 --force`,
      );
    }
    if (coverage.level !== "ok") store.warn(`本期信息源不完整：${describeCoverage(coverage).split("\n")[0]}`);
    const python = resolvePython(this.deps.root, this.deps.config.scanner.python);
    await runPython(python, [join(this.deps.root, VERSIONED_FILES.prepare_script), store.path("scan")], this.deps.root, { json: false });
    const candidates = store.read<CandidatesDocument>("candidates");
    store.write("index", `${candidates.candidates.map(indexLine).join("\n")}\n`);
    ctx.span.setAttributes({ "app.candidates.count": candidates.candidates.length, "app.hard_dropped.count": candidates.hard_dropped.length });
    ctx.notes.push(`候选 ${candidates.candidates.length} 条，脚本硬过滤 ${candidates.hard_dropped.length} 条`);
  }

  private async callModel(store: RunStore, ctx: StageContext, stage: "triage" | "judge" | "write", prompt: { system: string; user: string }) {
    const result = await this.deps.model.complete({
      stage,
      system: prompt.system,
      user: prompt.user,
      config: this.deps.config.models[stage],
      runId: store.id,
      parentContext: ctx.parent,
    });
    ctx.usage = addUsage(ctx.usage, result.usage);
    ctx.span.setAttribute("app.model", result.model);
    return result;
  }

  private async triage(store: RunStore, ctx: StageContext): Promise<void> {
    const candidates = store.read<CandidatesDocument>("candidates");
    const index = readFileSync(store.path("index"), "utf8").trim();
    const result = await this.callModel(store, ctx, "triage", triagePrompt(this.deps.root, index, candidates.candidates.length));
    const triage = parseTriage(result.text, candidates.candidates, this.deps.config.forceExamine);
    store.write("triage", triage);
    ctx.span.setAttributes({ "app.triage.examine": triage.examine.length, "app.triage.drop": triage.drop.length, "app.triage.forced": triage.forced.length });
    ctx.notes.push(`进入精判 ${triage.examine.length} 条，标题淘汰 ${triage.drop.length} 条`);
    if (triage.forced.length) ctx.notes.push(`按强制规则送入精判：${triage.forced.join(", ")}`);
    if (triage.missing.length) ctx.notes.push(`模型漏判、默认送入精判：${triage.missing.join(", ")}`);
    if (triage.unknown.length) ctx.notes.push(`模型输出了不存在的 id，已忽略：${triage.unknown.join(", ")}`);
  }

  private async judge(store: RunStore, ctx: StageContext): Promise<void> {
    const candidates = store.read<CandidatesDocument>("candidates");
    const triage = store.read<TriageResult>("triage");
    const byId = new Map(candidates.candidates.map((candidate) => [candidate.candidate_id, candidate]));
    const examined = triage.examine.map((id) => byId.get(id)!).filter(Boolean);
    if (!examined.length) {
      store.write("judgments", { attempts: 0, judgments: [] });
      ctx.notes.push("没有需要精判的候选");
      return;
    }
    let feedback: string | undefined;
    const attempts: Array<{ errors: string[] }> = [];
    for (let attempt = 1; attempt <= 2; attempt += 1) {
      const result = await this.callModel(store, ctx, "judge", judgePrompt(this.deps.root, examined, this.deps.config.maxSelectedEvents, feedback));
      let judgments: Judgment[] = [];
      let errors: string[];
      try {
        judgments = parseJudgments(result.text);
        errors = assembleDecisions({
          runId: store.id,
          classifierVersion: "check",
          candidates,
          triage,
          judgments,
          maxSelectedEvents: this.deps.config.maxSelectedEvents,
        }).errors;
      } catch (error) {
        errors = [(error as Error).message];
      }
      attempts.push({ errors });
      if (!errors.length) {
        store.write("judgments", { attempts: attempt, history: attempts, judgments });
        ctx.span.setAttribute("app.judge.attempts", attempt);
        if (attempt > 1) ctx.notes.push(`第 1 次输出有 ${attempts[0].errors.length} 处格式问题，已让模型修正`);
        return;
      }
      feedback = errors.slice(0, 30).map((error) => `- ${error}`).join("\n");
    }
    store.write("judgments", { attempts: attempts.length, history: attempts, judgments: [] });
    ctx.span.setAttribute("app.judge.attempts", attempts.length);
    throw new Error(`精判输出两次都不合格：\n${attempts.at(-1)!.errors.slice(0, 10).map((error) => `  - ${error}`).join("\n")}`);
  }

  private async assemble(store: RunStore, ctx: StageContext): Promise<void> {
    const { judgments } = store.read<{ judgments: Judgment[] }>("judgments");
    const result = assembleDecisions({
      runId: store.id,
      classifierVersion: store.stage("judge").versions?.selection_rules ?? store.manifest.versions.selection_rules,
      candidates: store.read<CandidatesDocument>("candidates"),
      triage: store.read<TriageResult>("triage"),
      judgments,
      maxSelectedEvents: this.deps.config.maxSelectedEvents,
    });
    if (result.errors.length || !result.document) throw new Error(result.errors.join("\n"));
    store.write("decisions", result.document);
    for (const warning of result.warnings) store.warn(warning);
    const summary = result.document.summary;
    ctx.span.setAttributes({ "app.selected.count": summary.selected, "app.selected.events": summary.selected_events, "app.pending.count": summary.pending });
    ctx.notes.push(`入选 ${summary.selected} 条（${summary.selected_events} 个事件），待定 ${summary.pending} 条`);
    for (const warning of result.warnings) ctx.notes.push(`⚠ ${warning}`);
  }

  private async review(store: RunStore, ctx: StageContext): Promise<void> {
    const coverage = store.has("coverage") ? store.read<CoverageReport>("coverage") : undefined;
    const review = await runReview(
      {
        runId: store.id,
        decisions: store.read<DecisionsDocument>("decisions"),
        warnings: store.manifest.warnings,
        coverageLine: coverage ? describeCoverage(coverage) : undefined,
      },
      this.deps.io,
    );
    store.write("review", review);
    const count = (human: string) => review.events.filter((event) => event.human === human).length;
    ctx.span.setAttributes({ "app.review.kept": count("keep"), "app.review.dropped": count("drop"), "app.review.added": count("add") });
    ctx.notes.push(`保留 ${count("keep")}，剔除 ${count("drop")}，补选 ${count("add")}`);
  }

  private loadWriterEvents(store: RunStore) {
    const scan = store.read<{ items?: Array<{ url: string; page_content?: string; content_status?: string }> }>("scan");
    return writerEvents(
      store.read<DecisionsDocument>("decisions"),
      store.read<ReviewDocument>("review"),
      scan.items ?? [],
      this.deps.config.writerContentMaxChars,
    );
  }

  private async write(store: RunStore, ctx: StageContext): Promise<void> {
    const events = this.loadWriterEvents(store);
    const previousDraft = store.has("draft") ? readFileSync(store.path("draft"), "utf8") : undefined;
    let draft: string;
    if (!events.length) {
      const [year, month, day] = store.manifest.date.split("-").map(Number);
      draft = `${year} 年 ${month} 月 ${day} 日Agent竞对动态追踪更新包括：\n\n今天没有经确认的竞对事件。\n`;
      ctx.notes.push("没有需要撰写的事件");
    } else {
      // Throws (stage fails, draft.md/final.md untouched) when no attempt produced a usable report.
      draft = await this.writeWithRetries(store, ctx, events);
    }
    store.write("draft", draft);
    // final.md is the user's working copy: refresh it only while it is still the untouched previous draft.
    const final = store.has("final") ? readFileSync(store.path("final"), "utf8") : undefined;
    if (final === undefined || final === previousDraft) {
      copyFileSync(store.path("draft"), store.path("final"));
    } else {
      ctx.notes.push(`⚠ final.md 已有人工修改，未覆盖；新初稿见 ${store.path("draft")}`);
    }
    ctx.span.setAttribute("app.write.events", events.length);
  }

  private async writeWithRetries(store: RunStore, ctx: StageContext, events: ReturnType<Pipeline["loadWriterEvents"]>): Promise<string> {
    const { maxAttempts, minOutputTokens } = this.deps.config.writer;
    const minTokens = Math.min(minOutputTokens, 150 * events.length);
    let feedback: string | undefined;
    let fallback: string | undefined;
    for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
      const result = await this.callModel(store, ctx, "write", writerPrompt(this.deps.root, store.manifest.date, events, feedback));
      const text = `${result.text.trim()}\n`;
      const verdict = validateWriterOutput(text, events, result.usage.output_tokens, minTokens);
      ctx.span.setAttribute("app.write.attempts", attempt);
      if (!verdict.problems.length) {
        ctx.notes.push(`已撰写 ${events.length} 个事件${attempt > 1 ? `（第 ${attempt} 次生成通过校验）` : ""}`);
        return text;
      }
      writeFileSync(join(store.dir, `draft.rejected-${attempt}.md`), text, "utf8");
      ctx.notes.push(`⚠ 第 ${attempt} 次生成未通过校验${verdict.usable ? "" : "（不是可用日报）"}：${verdict.problems.join("；")}`);
      if (verdict.usable) fallback = text;
      feedback = verdict.problems.map((problem) => `- ${problem}`).join("\n");
    }
    if (fallback !== undefined) {
      ctx.notes.push(`已撰写 ${events.length} 个事件：采用最后一次可用稿，剩余问题见 check`);
      return fallback;
    }
    throw new Error(
      `连续 ${maxAttempts} 次生成都不是可用的日报，未写入 draft.md / final.md。被拒的输出见 ${join(store.dir, "draft.rejected-*.md")}`,
    );
  }

  private async check(store: RunStore, ctx: StageContext): Promise<void> {
    const checks: ChecksDocument = checkDraft(readFileSync(store.path("draft"), "utf8"), this.loadWriterEvents(store));
    store.write("checks", checks);
    for (const item of checks.items) {
      const child = this.tracer.startSpan(`check ${item.name}`, { kind: SpanKind.INTERNAL, attributes: { ...this.runAttributes(store, "check"), "openinference.span.kind": "EVALUATOR", "app.check.name": item.name, "app.check.passed": item.passed } }, ctx.parent);
      if (!item.passed) child.setAttribute("app.check.details", item.details.join("\n").slice(0, 4000));
      child.end();
    }
    const failed = checks.items.filter((item) => !item.passed);
    ctx.span.setAttribute("app.checks.passed", checks.passed);
    if (failed.length) {
      for (const item of failed) {
        store.warn(`交付前检查未通过：${item.name}`);
        ctx.notes.push(`⚠ ${item.name}：${item.details.join("；")}`);
      }
    } else {
      ctx.notes.push("交付前检查全部通过");
    }
  }

  private async finalizeStage(store: RunStore, ctx: StageContext): Promise<void> {
    const read = <T>(name: keyof typeof FILES): T | undefined => (store.has(name) ? store.read<T>(name) : undefined);
    const text = (name: "draft" | "final") => (store.has(name) ? readFileSync(store.path(name), "utf8") : undefined);
    const metrics = computeMetrics({
      manifest: store.manifest,
      coverage: read("coverage"),
      decisions: read("decisions"),
      review: read("review"),
      checks: read("checks"),
      draft: text("draft"),
      final: text("final"),
    });
    store.write("metrics", metrics);
    if (metrics.review) {
      ctx.span.setAttributes({
        ...(metrics.review.precision !== null ? { "app.metrics.precision": metrics.review.precision } : {}),
        ...(metrics.review.recall !== null ? { "app.metrics.recall": metrics.review.recall } : {}),
      });
    }
    if (metrics.edit_ratio !== null) ctx.span.setAttribute("app.metrics.edit_ratio", metrics.edit_ratio);
    const percent = (value: number | null) => (value === null ? "—" : `${Math.round(value * 100)}%`);
    if (store.has("final")) {
      try {
        const { document } = exportNews(this.deps.root, store.dir);
        ctx.notes.push(`网站新闻已导出 ${document.items.length} 条（news.json）`);
      } catch (error) {
        throw new Error(`网站新闻导出失败：${error instanceof Error ? error.message : String(error)}`);
      }
    }
    if (existsSync(join(store.dir, "state.next.json"))) {
      await this.deps.scanner.commitState(store.dir);
      ctx.notes.push("扫描基线已更新");
    } else if (store.manifest.target_date) {
      ctx.notes.push("按日期扫描，不更新扫描基线");
    } else {
      ctx.notes.push("扫描基线此前已提交，跳过");
    }
    ctx.notes.push(
      `覆盖率 ${percent(metrics.coverage)} · 筛选准确率 ${percent(metrics.review?.precision ?? null)} · 召回率 ${percent(metrics.review?.recall ?? null)} · 改稿比例 ${percent(metrics.edit_ratio)}`,
    );
  }

  // ------------------------------------------------------------ tracing

  private runAttributes(store: RunStore, stage: StageName) {
    return { "session.id": store.id, "app.run_id": store.id, "app.stage": stage };
  }

  private stageSpan(stage: StageName, store?: RunStore, extra: Record<string, string | number> = {}): Span {
    return this.tracer.startSpan(`stage ${stage}`, {
      kind: SpanKind.INTERNAL,
      attributes: {
        "openinference.span.kind": "CHAIN",
        "app.stage": stage,
        ...(store ? this.runAttributes(store, stage) : {}),
        ...extra,
      },
    });
  }
}
