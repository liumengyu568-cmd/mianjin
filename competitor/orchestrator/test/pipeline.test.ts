import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { InMemorySpanExporter, SimpleSpanProcessor, TracerProvider } from "@opentelemetry/sdk-trace";

import { parseDailyArgs, parseTargetDate } from "../src/daily.js";
import { DEFAULT_CONFIG } from "../src/pipeline/config.js";
import { Pipeline } from "../src/pipeline/pipeline.js";
import { extractJson, writerPrompt } from "../src/pipeline/prompts.js";
import { RunStore } from "../src/pipeline/run.js";
import { assembleDecisions } from "../src/pipeline/stages/assemble.js";
import { checkDraft, validateWriterOutput } from "../src/pipeline/stages/check.js";
import { coverageReport } from "../src/pipeline/stages/coverage.js";
import { editRatio, type RunMetrics } from "../src/pipeline/stages/metrics.js";
import { parseTriage } from "../src/pipeline/stages/triage.js";
import {
  emptyUsage,
  type Candidate,
  type CandidatesDocument,
  type DecisionsDocument,
  type Manifest,
  type ModelRequest,
  type ModelRunner,
  type ReviewDocument,
  type ReviewIO,
  type ScannerClient,
  type ScanSummary,
} from "../src/pipeline/types.js";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");

function candidate(id: string, title: string, overrides: Partial<Candidate> = {}): Candidate {
  return {
    candidate_id: id,
    source_id: "src",
    source: "Example",
    source_type: "website",
    title,
    url: `https://example.test/${id}`,
    content_status: "success",
    body_excerpt: "body",
    ...overrides,
  };
}

const CANDIDATES: CandidatesDocument = {
  schema_version: 1,
  scan_id: "scan-x",
  summary: {},
  hard_dropped: [{ candidate_id: "c_0009", url: "https://example.test/c_0009", title: "Webinar", reason_code: "EVT" }],
  candidates: [
    candidate("c_0001", "Customer story"),
    candidate("c_0002", "Cursor ships live apps"),
    candidate("c_0003", "Atlassian Q1 earnings letter"),
    candidate("c_0004", "OpenAI model launch", { content_status: "failed", body_excerpt: "" }),
  ],
};

test("extractJson reads fenced and bare JSON", () => {
  assert.deepEqual(extractJson("说明\n```json\n{\"a\": 1}\n```\n"), { a: 1 });
  assert.deepEqual(extractJson("结果：[1, 2] 完"), [1, 2]);
  assert.throws(() => extractJson("没有 JSON"));
});

test("triage forces priority titles to the judge and examines anything the model skipped", () => {
  const reply = '```json\n{"examine": ["c_0002", "c_9999"], "drop": [{"id": "c_0001", "reason_code": "case"}, {"id": "c_0003", "reason_code": "OFF"}]}\n```';
  const triage = parseTriage(reply, CANDIDATES.candidates, DEFAULT_CONFIG.forceExamine);
  assert.deepEqual(triage.examine, ["c_0002", "c_0003", "c_0004"]);
  assert.deepEqual(triage.drop, [{ id: "c_0001", reason_code: "CASE" }]);
  assert.deepEqual(triage.forced, ["c_0003"]);
  assert.deepEqual(triage.missing, ["c_0004"]);
  assert.deepEqual(triage.unknown, ["c_9999"]);
});

const TRIAGE = { examine: ["c_0002", "c_0003", "c_0004"], drop: [{ id: "c_0001", reason_code: "CASE" }], forced: [], missing: [], unknown: [] };
const selected = (id: string, key: string) => ({
  candidate_id: id,
  decision: "selected" as const,
  category: "AI coding",
  dynamic_type: "功能更新",
  cn_title: "标题",
  event_key: key,
  reason_code: "HIGH_PRIORITY",
  reason: "r",
});

test("assemble rejects incomplete judgments so the model can be asked to fix them", () => {
  const result = assembleDecisions({
    runId: "r",
    classifierVersion: "v",
    candidates: CANDIDATES,
    triage: TRIAGE,
    judgments: [
      { candidate_id: "c_0002", decision: "selected" },
      { candidate_id: "c_0003", decision: "maybe" as never },
      { candidate_id: "c_0001", decision: "dropped" },
    ],
    maxSelectedEvents: 8,
  });
  assert.equal(result.document, undefined);
  assert.ok(result.errors.some((error) => error.startsWith("c_0002") && error.includes("category")));
  assert.ok(result.errors.some((error) => error.startsWith("c_0003") && error.includes("decision")));
  assert.ok(result.errors.some((error) => error.startsWith("c_0001") && error.includes("不在本次精判清单")));
  assert.ok(result.errors.some((error) => error.startsWith("c_0004") && error.includes("缺少判断结果")));
});

test("assemble gives every candidate exactly one decision and counts by script", () => {
  const result = assembleDecisions({
    runId: "r",
    classifierVersion: "v",
    candidates: CANDIDATES,
    triage: TRIAGE,
    judgments: [selected("c_0002", "Cursor|apps"), selected("c_0003", "Atlassian|财报"), selected("c_0004", "OpenAI|model")],
    maxSelectedEvents: 1,
  });
  assert.deepEqual(result.errors, []);
  const document = result.document!;
  assert.deepEqual(document.decisions.map((record) => record.candidate_id).sort(), ["c_0001", "c_0002", "c_0003", "c_0004", "c_0009"]);
  assert.ok(document.decisions.every((record) => ["selected", "pending", "dropped"].includes(record.decision) && record.url));
  // Failed content can never be "selected".
  assert.equal(document.decisions.find((record) => record.candidate_id === "c_0004")!.decision, "pending");
  assert.deepEqual(document.summary, {
    candidates: 5, hard_dropped: 1, triage_dropped: 1, judged: 3, selected: 2, pending: 1, dropped: 2, selected_events: 2,
  });
  assert.ok(document.warnings.some((warning) => warning.includes("超过上限")));
});

test("coverage report groups identical errors and applies thresholds", () => {
  const scan = {
    summary: { source_count: 57, unconfirmed_source_count: 22 },
    unconfirmed_sources: [
      ...Array.from({ length: 20 }, (_, index) => ({ source_id: `x-${index}`, error: "Playwright Sync API inside the asyncio loop." })),
      { source_id: "bvp", error: "no links" },
      { source_id: "sequoia", error: "no links" },
    ],
  } as unknown as ScanSummary;
  const report = coverageReport(scan, DEFAULT_CONFIG);
  assert.equal(report.coverage, 0.614);
  assert.equal(report.level, "block");
  assert.equal(report.error_groups[0].count, 20);
  assert.equal(coverageReport({ ...scan, summary: { source_count: 57, unconfirmed_source_count: 2 }, unconfirmed_sources: [] } as never, DEFAULT_CONFIG).level, "ok");
  assert.equal(coverageReport({ ...scan, summary: { source_count: 57, unconfirmed_source_count: 5 }, unconfirmed_sources: [] } as never, DEFAULT_CONFIG).level, "warn");
});

test("draft check flags sources that were never read and uncited events", () => {
  const events = [{
    event_key: "OpenAI|Cyber",
    category: "大模型公司",
    dynamic_type: "功能更新",
    cn_title: "t",
    decision: "selected" as const,
    sources: [
      { candidate_id: "c_1", title: "TC", url: "https://tc.test/a", content_status: "success", page_content: "x" },
      { candidate_id: "c_2", title: "Official", url: "https://openai.test/b", content_status: "failed", page_content: "" },
    ],
  }];
  const good = "2026 年 11 月 6 日Agent竞对动态追踪更新包括：\n\n- 正文（[source](https://tc.test/a)）\n";
  assert.equal(checkDraft(good, events).passed, true);

  const bad = "# 成稿\n\n- 正文（[OpenAI 公告](https://openai.test/b)，[other](https://else.test/c)）\n";
  const checks = checkDraft(bad, events);
  const byName = Object.fromEntries(checks.items.map((item) => [item.name, item]));
  assert.equal(byName.header.passed, false);
  assert.equal(byName.source_urls.details.length, 2);
  assert.ok(byName.source_urls.details[0].includes("正文未抓取成功"));
  assert.equal(byName.events_cited.passed, false);
});

test("edit ratio is 0 for an untouched draft and grows with changes", () => {
  assert.equal(editRatio("a\nb\nc\nd", "a\nb\nc\nd"), 0);
  assert.equal(editRatio("a\nb\nc\nd", "a\nb\nX\nd"), 0.25);
});

test("parseDailyArgs understands the documented commands", () => {
  assert.deepEqual(parseDailyArgs([]), { command: "run", hours: undefined, force: false, until: undefined });
  assert.deepEqual(parseDailyArgs(["72", "--force"]), { command: "run", hours: 72, force: true, until: undefined });
  assert.deepEqual(parseDailyArgs(["stage", "judge", "abc", "--until", "assemble"]), { command: "stage", stage: "judge", run: "abc", force: false, until: "assemble" });
  assert.throws(() => parseDailyArgs(["500"]), /1 到 168/);
  assert.throws(() => parseDailyArgs(["stage", "nope"]), /阶段必须是/);
});

// ------------------------------------------------------------------ end to end with fakes

function scanDocument() {
  const item = (source: string, title: string, slug: string, content = "Full page text with 22.5% growth.", status = "success") => ({
    source_id: source.toLowerCase(),
    source_name: source,
    source_type: "website",
    title,
    url: `https://example.test/${slug}`,
    published_at: "2026-11-13T08:00:00+00:00",
    time_evidence: "feed",
    page_content: content,
    content_status: status,
    error: status === "success" ? null : "403 Forbidden",
  });
  return {
    schema_version: 1,
    scan_id: "scan-20261113T160000-abcdef123456",
    generated_at: "2026-11-13T16:00:00+08:00",
    window_hours: 24,
    summary: { source_count: 57, unconfirmed_source_count: 1 },
    items: [
      item("Cursor Changelog", "Cursor ships live apps", "cursor"),
      item("Atlassian", "Atlassian Q1 FY27 shareholder letter", "atlassian"),
      item("OpenAI News", "Customer story: a bank adopts ChatGPT", "case"),
      item("Workspace Updates", "Forms gets insights", "forms"),
      item("OpenAI News", "New cyber model", "cyber", "", "failed"),
    ],
  };
}

class FakeScanner implements ScannerClient {
  committed: string[] = [];
  dates: Array<string | undefined> = [];
  constructor(private readonly runDir: string, private readonly unconfirmed = 1) {}
  async scan(_hours: number, _headless: boolean, date?: string): Promise<ScanSummary> {
    this.dates.push(date);
    if (date) {
      // Mirrors the scanner: a dated scan has no state.next.json and reports its target day.
      const document = { ...scanDocument(), target_date: date };
      mkdirSync(this.runDir, { recursive: true });
      writeFileSync(join(this.runDir, "scan.json"), JSON.stringify(document));
      return {
        scan_id: document.scan_id,
        generated_at: document.generated_at,
        window_hours: 24,
        summary: { source_count: 57, unconfirmed_source_count: this.unconfirmed },
        unconfirmed_sources: [],
        output_path: join(this.runDir, "scan.json"),
        run_dir: this.runDir,
        elapsed_seconds: 1,
        target_date: date,
      };
    }
    const document = scanDocument();
    mkdirSync(this.runDir, { recursive: true });
    writeFileSync(join(this.runDir, "scan.json"), JSON.stringify(document));
    writeFileSync(join(this.runDir, "state.next.json"), "{}");
    return {
      scan_id: document.scan_id,
      generated_at: document.generated_at,
      window_hours: 24,
      summary: { source_count: 57, unconfirmed_source_count: this.unconfirmed },
      unconfirmed_sources: Array.from({ length: this.unconfirmed }, (_, index) => ({ source_id: `s${index}`, error: "boom" })),
      output_path: join(this.runDir, "scan.json"),
      run_dir: this.runDir,
      elapsed_seconds: 1,
    };
  }
  async commitState(runDir: string): Promise<void> { this.committed.push(runDir); }
  async baseline(): Promise<Record<string, unknown>> { return {}; }
}

class FakeModel implements ModelRunner {
  requests: ModelRequest[] = [];
  /** Overrides the writer reply (e.g. to simulate a model that tries to call tools it does not have). */
  writerReply?: string;
  private judgeCalls = 0;
  async complete(request: ModelRequest) {
    this.requests.push(request);
    const usage = { ...emptyUsage(), input_tokens: 100, output_tokens: 10, model_calls: 1 };
    const reply = (text: string) => ({ text, usage, model: "fake/model" });
    if (request.stage === "triage") {
      // Drops the customer story, wrongly drops the earnings letter, forgets the cyber model.
      return reply('```json\n{"examine": ["c_0001", "c_0004"], "drop": [{"id": "c_0003", "reason_code": "CASE"}, {"id": "c_0002", "reason_code": "OFF"}]}\n```');
    }
    if (request.stage === "judge") {
      this.judgeCalls += 1;
      const full = (id: string, key: string) => ({ candidate_id: id, decision: "selected", category: "AI coding", dynamic_type: "功能更新", cn_title: `${key} 标题`, event_key: key, reason_code: "HIGH_PRIORITY", reason: "r" });
      const list: unknown[] = [
        full("c_0001", "Cursor|live apps"),
        this.judgeCalls === 1 ? { candidate_id: "c_0002", decision: "selected" } : full("c_0002", "Atlassian|财报"),
        full("c_0004", "Google|Forms"),
        full("c_0005", "OpenAI|cyber"),
      ];
      return reply(`\`\`\`json\n${JSON.stringify(list)}\n\`\`\``);
    }
    if (this.writerReply !== undefined) return reply(this.writerReply);
    return reply(
      "2026 年 11 月 13 日Agent竞对动态追踪更新包括：\n\nAI coding\n-Cursor\n- 【功能更新】\n  - Cursor 标题\n    - 正文（[source](https://example.test/cursor)）\n" +
        "\n企业知识问答\n-Atlassian\n- 【新闻动态】\n  - 财报\n    - 增长 22.5%（[source](https://example.test/atlassian)）\n",
    );
  }
}

function scriptedIO(answers: string[]): ReviewIO & { output: string[]; questions: string[] } {
  const output: string[] = [];
  const questions: string[] = [];
  return {
    output,
    questions,
    print: (text) => { output.push(text); },
    ask: async (question) => {
      questions.push(question);
      return answers.shift() ?? "";
    },
  };
}

test("pipeline runs scan → draft with a retry, review data, isolated stages and stage spans", async () => {
  const runDir = join(mkdtempSync(join(tmpdir(), "pipeline-")), "2026-11-13_abcdef123456");
  const scanner = new FakeScanner(runDir);
  const model = new FakeModel();
  // keep Cursor, keep Atlassian, drop Forms "常规功能更新", pending cyber: skip, list dropped, add c_0003, reason, done
  const io = scriptedIO(["", "y", "n 常规功能更新", "", "l", "c_0003", "想看客户案例", ""]);
  const exporter = new InMemorySpanExporter();
  const provider = new TracerProvider({ spanProcessors: [new SimpleSpanProcessor({ exporter })] });
  const pipeline = new Pipeline({ root: ROOT, config: DEFAULT_CONFIG, scanner, model, io, interactive: true, tracer: provider.getTracer("test") });

  const store = await pipeline.run({ hours: 24 });
  const manifest = JSON.parse(readFileSync(join(runDir, "manifest.json"), "utf8")) as Manifest;
  for (const stage of ["scan", "prepare", "triage", "judge", "assemble", "review", "write", "check"] as const) {
    assert.equal(manifest.stages[stage]?.status, "done", `${stage}: ${manifest.stages[stage]?.error}`);
  }
  assert.equal(manifest.stages.finalize?.status, "pending");
  assert.match(manifest.versions.selection_rules, /^sha256:[0-9a-f]{12}$/);
  assert.equal(manifest.trace.session_id, "2026-11-13_abcdef123456");

  // Triage only saw the compact index; forced + missing ids reached the judge.
  const triageRequest = model.requests.find((request) => request.stage === "triage")!;
  assert.ok(triageRequest.user.includes("c_0002 | Atlassian | Atlassian Q1 FY27 shareholder letter"));
  assert.ok(!triageRequest.user.includes("Full page text"));
  const triage = store.read<{ examine: string[]; forced: string[]; missing: string[] }>("triage");
  assert.deepEqual(triage.examine, ["c_0001", "c_0002", "c_0004", "c_0005"]);
  assert.deepEqual(triage.forced, ["c_0002"]);
  assert.deepEqual(triage.missing, ["c_0005"]);

  // The judge was called twice: the first reply missed fields and was sent back with feedback.
  const judgeRequests = model.requests.filter((request) => request.stage === "judge");
  assert.equal(judgeRequests.length, 2);
  assert.ok(judgeRequests[1].user.includes("上一次输出的问题") && judgeRequests[1].user.includes("c_0002"));
  assert.equal(manifest.stages.judge?.usage?.model_calls, 2);

  const decisions = store.read<DecisionsDocument>("decisions");
  assert.equal(decisions.decisions.length, 5);
  assert.equal(decisions.decisions.find((record) => record.candidate_id === "c_0005")!.decision, "pending");
  assert.equal(decisions.summary.selected_events, 3);

  const review = store.read<ReviewDocument>("review");
  assert.deepEqual(review.events.map((event) => [event.event_key, event.agent, event.human]), [
    ["Cursor|live apps", "selected", "keep"],
    ["Atlassian|财报", "selected", "keep"],
    ["Google|Forms", "selected", "drop"],
    ["OpenAI|cyber", "pending", "skip"],
    [review.events[4].event_key, "dropped", "add"],
  ]);
  assert.equal(review.events[2].reason, "常规功能更新");
  assert.equal(review.events[4].reason, "想看客户案例");
  assert.equal(review.missed_check, "full");

  // The writer starts from a fresh context: confirmed events with full text, nothing from screening.
  const writeRequest = model.requests.find((request) => request.stage === "write")!;
  assert.ok(writeRequest.user.includes("Full page text with 22.5% growth."));
  assert.ok(writeRequest.user.includes("https://example.test/case"));
  assert.ok(!writeRequest.user.includes("https://example.test/forms"));
  assert.ok(!writeRequest.user.includes("https://example.test/cyber"));
  assert.ok(writeRequest.system.includes("2026 年 11 月 13 日Agent竞对动态追踪更新包括："));

  // Draft copied to final.md; the added event was not cited, so the check flags it.
  assert.equal(readFileSync(join(runDir, "final.md"), "utf8"), readFileSync(join(runDir, "draft.md"), "utf8"));
  const checks = store.read<{ passed: boolean; items: Array<{ name: string; passed: boolean }> }>("checks");
  assert.deepEqual(checks.items.map((item) => [item.name, item.passed]), [["header", true], ["source_urls", true], ["events_cited", false]]);

  // Scan baseline is only committed at finalize.
  assert.deepEqual(scanner.committed, []);
  writeFileSync(join(runDir, "final.md"), `${readFileSync(join(runDir, "draft.md"), "utf8")}\n补充一行\n`);
  await pipeline.finalize(runDir);
  assert.deepEqual(scanner.committed, [runDir]);
  const metrics = JSON.parse(readFileSync(join(runDir, "metrics.json"), "utf8")) as RunMetrics;
  assert.equal(metrics.review?.precision, 0.667);
  assert.equal(metrics.review?.recall, 0.667);
  assert.ok(metrics.edit_ratio! > 0);
  // triage 1 + judge 2 + write 3: the uncited added event makes the writer retry, then the last usable draft is kept.
  assert.equal(metrics.usage.total.model_calls, 6);
  assert.equal(RunStore.open(runDir).nextStage(), undefined);

  await provider.forceFlush();
  const spans = exporter.getFinishedSpans();
  const stageSpans = spans.filter((span) => span.name.startsWith("stage "));
  assert.deepEqual(stageSpans.map((span) => span.name.slice(6)), ["scan", "prepare", "triage", "judge", "assemble", "review", "write", "check", "finalize"]);
  for (const span of stageSpans) {
    assert.equal(span.attributes["session.id"], "2026-11-13_abcdef123456");
    assert.equal(span.attributes["openinference.span.kind"], "CHAIN");
  }
  assert.equal(stageSpans[0].attributes["app.scan.coverage"], 0.982);
  assert.equal(spans.filter((span) => span.name.startsWith("check ")).length, 3);
  await provider.shutdown();
});

test("low coverage blocks the run until --force, and non-interactive runs stop before review", async () => {
  const runDir = join(mkdtempSync(join(tmpdir(), "pipeline-")), "2026-11-13_abcdef123456");
  const scanner = new FakeScanner(runDir, 22);
  const model = new FakeModel();
  const io = scriptedIO([]);
  const pipeline = new Pipeline({ root: ROOT, config: DEFAULT_CONFIG, scanner, model, io, interactive: false });

  const store = await pipeline.run({});
  assert.equal(RunStore.open(store.dir).stage("prepare").status, "blocked");
  assert.equal(model.requests.length, 0);
  assert.ok(io.output.some((line) => line.includes("--force")));

  await pipeline.resume(runDir, { force: true });
  const resumed = RunStore.open(runDir);
  assert.equal(resumed.stage("assemble").status, "done");
  assert.equal(resumed.stage("review").status, "pending");
  assert.ok(resumed.manifest.warnings.some((warning) => warning.includes("信息源不完整")));
  assert.ok(io.output.some((line) => line.includes("npm run daily -- review")));
  assert.equal(existsSync(join(runDir, "draft.md")), false);
});

test("writer output that only tries to read references is rejected: write fails, no draft, no finalize prompt", async () => {
  const runDir = join(mkdtempSync(join(tmpdir(), "pipeline-")), "2026-11-13_abcdef123456");
  const scanner = new FakeScanner(runDir);
  const model = new FakeModel();
  model.writerReply = "<details>\n<summary>读取写作规范与参考资料</summary>\n\n```bash\ncat references/style-guide.md references/editorial-profile.md 2>/dev/null\n```\n\n</details>";
  const io = scriptedIO(["", "y", "n 常规功能更新", "", "l", "c_0003", "想看客户案例", ""]);
  const pipeline = new Pipeline({ root: ROOT, config: DEFAULT_CONFIG, scanner, model, io, interactive: true });

  await pipeline.run({ hours: 24 });
  const store = RunStore.open(runDir);
  assert.equal(store.stage("write").status, "failed");
  assert.equal(store.stage("check").status, "pending");
  assert.equal(model.requests.filter((request) => request.stage === "write").length, DEFAULT_CONFIG.writer.maxAttempts);
  // Retries tell the model what went wrong.
  assert.ok(model.requests.filter((request) => request.stage === "write")[1].user.includes("上一次输出的问题"));
  assert.equal(existsSync(join(runDir, "draft.md")), false);
  assert.equal(existsSync(join(runDir, "final.md")), false);
  assert.ok(existsSync(join(runDir, "draft.rejected-1.md")));
  assert.ok(!io.output.some((line) => line.includes("finalize")));
  await assert.rejects(pipeline.finalize(runDir), /还有阶段未完成/);
});

test("writer prompt tells the model it has no tools and embeds the references", () => {
  const prompt = writerPrompt(ROOT, "2026-11-24", []);
  assert.ok(prompt.system.startsWith("## 运行方式"));
  assert.ok(prompt.system.includes("没有任何工具"));
  assert.ok(prompt.system.includes("### references/style-guide.md"));
  assert.ok(prompt.system.includes("### references/editorial-profile.md"));
  assert.ok(writerPrompt(ROOT, "2026-11-24", [], "- 首行不对").user.includes("上一次输出的问题"));
});

test("validateWriterOutput separates broken output from an imperfect but usable report", () => {
  const events = [
    { event_key: "A|x", category: "AI coding", dynamic_type: "功能更新", cn_title: "A", decision: "selected" as const, sources: [{ candidate_id: "c_1", title: "a", url: "https://a.test/1", content_status: "success", page_content: "a" }] },
    { event_key: "B|y", category: "AI coding", dynamic_type: "功能更新", cn_title: "B", decision: "selected" as const, sources: [{ candidate_id: "c_2", title: "b", url: "https://b.test/2", content_status: "success", page_content: "b" }] },
  ];
  const header = "2026 年 11 月 24 日Agent竞对动态追踪更新包括：\n\n";
  const broken = validateWriterOutput("<details>\n```bash\ncat references/style-guide.md\n```\n</details>\n", events, 72, 300);
  assert.equal(broken.usable, false);
  assert.ok(broken.problems.length >= 3);
  const partial = validateWriterOutput(`${header}- A 正文（[source](https://a.test/1)）\n`, events, 800, 300);
  assert.equal(partial.usable, true);
  assert.equal(partial.problems.length, 1);
  const good = validateWriterOutput(`${header}- A（[source](https://a.test/1)）\n- B（[source](https://b.test/2)）\n`, events, 800, 300);
  assert.deepEqual(good, { problems: [], usable: true });
});

test("parseTargetDate accepts the common date forms and refuses future days", () => {
  const now = new Date("2026-11-25T06:00:00Z"); // 14:00 Beijing
  for (const value of ["2026-11-19", "2026/11/19", "2026年11月19日", "11-19", "11/19", "11月19日", "11月19"]) {
    assert.equal(parseTargetDate(value, now), "2026-11-19", value);
  }
  assert.equal(parseTargetDate("resume", now), undefined);
  assert.equal(parseTargetDate("2026-11-25", now), "2026-11-25");
  assert.throws(() => parseTargetDate("11-26", now), /还没到/);
  assert.throws(() => parseTargetDate("2026-02-30", now), /不是有效日期/);

  assert.deepEqual(parseDailyArgs(["11-19"], now), { command: "run", hours: undefined, force: false, until: undefined, date: "2026-11-19" });
  assert.deepEqual(parseDailyArgs(["--date", "11月19日", "--force"], now), { command: "run", hours: undefined, force: true, until: undefined, date: "2026-11-19" });
  assert.deepEqual(parseDailyArgs(["run", "2026-11-19"], now), { command: "run", hours: undefined, force: false, until: undefined, date: "2026-11-19" });
  assert.throws(() => parseDailyArgs(["72", "--date", "11-19"], now), /不能同时指定小时数/);
  assert.throws(() => parseDailyArgs(["resume", "--date", "11-19"], now), /只能用于新建扫描/);
});

test("a dated run is named, headed and finalized for that day without touching the baseline", async () => {
  const runDir = join(mkdtempSync(join(tmpdir(), "pipeline-")), "2026-11-19_abcdef123456");
  const scanner = new FakeScanner(runDir);
  const model = new FakeModel();
  const io = scriptedIO(["", "y", "n 常规功能更新", "", "", ""]);
  const pipeline = new Pipeline({ root: ROOT, config: DEFAULT_CONFIG, scanner, model, io, interactive: true });

  const store = await pipeline.run({ date: "2026-11-19" });
  assert.deepEqual(scanner.dates, ["2026-11-19"]);
  assert.equal(store.manifest.date, "2026-11-19");
  assert.equal(store.manifest.target_date, "2026-11-19");
  assert.ok(io.output.some((line) => line.includes("扫描 2026-11-19 全天")));
  const writeRequest = model.requests.find((request) => request.stage === "write")!;
  assert.ok(writeRequest.system.includes("2026 年 11 月 19 日Agent竞对动态追踪更新包括："));

  await pipeline.finalize(runDir);
  assert.deepEqual(scanner.committed, []);
  assert.ok(RunStore.open(runDir).stage("finalize").notes?.includes("按日期扫描，不更新扫描基线"));
});
