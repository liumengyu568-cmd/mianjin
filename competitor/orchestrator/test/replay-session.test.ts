import assert from "node:assert/strict";
import { mkdtempSync, utimesSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

import { SpanStatusCode } from "@opentelemetry/api";
import { InMemorySpanExporter, SimpleSpanProcessor, TracerProvider } from "@opentelemetry/sdk-trace";

import { parseSession, projectSessionDir, replaySession, resolveSessionFiles } from "../src/replay-session.js";

const T0 = Date.parse("2026-11-06T08:00:00.000Z");
const iso = (offsetMs: number) => new Date(T0 + offsetMs).toISOString();
const usage = (input: number, output: number) => ({
  input, output, cacheRead: 0, cacheWrite: 0, totalTokens: input + output,
  cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
});

function line(id: string, parentId: string | null, offsetMs: number, message: Record<string, unknown>) {
  return { type: "message", id, parentId, timestamp: iso(offsetMs), message: { timestamp: T0 + offsetMs, ...message } };
}

function sessionFixture(): string {
  const entries: unknown[] = [
    { type: "session", version: 3, id: "sess-1", timestamp: iso(0), cwd: "/Users/me/agent" },
    line("s1", null, 0, { role: "system", content: "", sections: { preamble: "You track competitors.", tools: "<tools/>" } }),
    line("u1", "s1", 1_000, { role: "user", content: [{ type: "text", text: "/daily-competitor 24" }] }),
    line("a1", "u1", 4_000, {
      timestamp: T0 + 1_000, role: "assistant", provider: "deepseek", model: "deepseek-v4-pro", stopReason: "toolUse", usage: usage(7000, 200),
      content: [
        { type: "text", text: "先扫描" },
        { type: "toolCall", id: "c1", name: "mcp__scan", arguments: { hours: 24 } },
        { type: "toolCall", id: "c2", name: "read", arguments: { path: "big.json" } },
      ],
    }),
    line("r2", "a1", 4_010, { role: "toolResult", toolCallId: "c2", toolName: "read", content: [{ type: "text", text: "{...}" }], isError: false }),
    line("r1", "r2", 64_000, { role: "toolResult", toolCallId: "c1", toolName: "mcp__scan", content: [{ type: "text", text: "login expired" }], isError: true }),
    // An abandoned branch: must not be replayed.
    line("x1", "r1", 65_000, { role: "assistant", provider: "deepseek", model: "deepseek-v4-pro", stopReason: "stop", usage: usage(1, 1), content: [{ type: "text", text: "ABANDONED" }] }),
    line("a2", "r1", 70_000, { timestamp: T0 + 64_000, role: "assistant", provider: "deepseek", model: "deepseek-v4-pro", stopReason: "stop", usage: usage(30000, 500), content: [{ type: "text", text: "3 条待确认" }] }),
    line("s2", "a2", 70_500, { role: "system", content: "", sections: { skills: "<skills/>" } }),
    { type: "compaction", id: "k1", parentId: "s2", timestamp: iso(71_000), summary: "扫描了 37 个站点", firstKeptEntryId: "a2" },
    line("u2", "k1", 80_000, { role: "user", content: [{ type: "text", text: "确认，开始写作" }] }),
    line("a3", "u2", 200_000, { timestamp: T0 + 80_000, role: "assistant", provider: "deepseek", model: "deepseek-v4-pro", stopReason: "stop", usage: usage(40000, 3000), content: [{ type: "text", text: "写作完成" }] }),
  ];
  return entries.map((entry) => JSON.stringify(entry)).join("\n") + "\n";
}

async function replayFixture() {
  const exporter = new InMemorySpanExporter();
  const provider = new TracerProvider({ spanProcessors: [new SimpleSpanProcessor({ exporter })] });
  const session = parseSession(sessionFixture());
  const summary = replaySession(session, { tracer: provider.getTracer("test") });
  await provider.forceFlush();
  const spans = exporter.getFinishedSpans();
  await provider.shutdown();
  const ms = (span: (typeof spans)[number]) => span.startTime[0] * 1000 + span.startTime[1] / 1e6;
  const duration = (span: (typeof spans)[number]) => span.duration[0] * 1000 + span.duration[1] / 1e6;
  const byName = (name: string) => spans.filter((span) => span.name === name).sort((a, b) => ms(a) - ms(b));
  return { session, summary, spans, ms, duration, byName };
}

test("follows the active branch only", () => {
  const session = parseSession(sessionFixture());
  assert.equal(session.id, "sess-1");
  assert.ok(!session.entries.some((entry) => entry.id === "x1"));
  assert.equal(session.entries.at(-1)?.id, "a3");
});

test("rebuilds one trace per user prompt with content, original times and session id", async () => {
  const { summary, spans, ms, duration, byName } = await replayFixture();
  assert.deepEqual(summary, { runs: 2, llmCalls: 3, toolCalls: 2 });
  assert.equal(spans.length, 2 + 3 + 2);
  for (const span of spans) assert.equal(span.attributes["session.id"], "sess-1");

  const [scanRun, writeRun] = byName("invoke_agent competitor-tracker");
  assert.equal(scanRun.attributes["input.value"], "/daily-competitor 24");
  assert.equal(scanRun.attributes["output.value"], "3 条待确认");
  assert.equal(ms(scanRun), T0 + 1_000);
  assert.equal(duration(scanRun), 69_000);
  assert.equal(writeRun.attributes["input.value"], "确认，开始写作");
  assert.notEqual(scanRun.spanContext().traceId, writeRun.spanContext().traceId);

  const chats = byName("chat deepseek-v4-pro");
  assert.equal(chats.length, 3);
  // LLM call runs from the message timestamp (request start) until the response was saved.
  assert.equal(ms(chats[0]), T0 + 1_000);
  assert.equal(duration(chats[0]), 3_000);
  assert.equal(chats[0].attributes["llm.provider"], "deepseek");
  assert.equal(chats[0].attributes["llm.token_count.total"], 7200);
  assert.equal(chats[0].attributes["llm.input_messages.0.message.content"], "You track competitors.\n\n<tools/>");
  assert.equal(chats[0].attributes["llm.input_messages.1.message.content"], "/daily-competitor 24");
  assert.equal(chats[0].attributes["llm.output_messages.0.message.tool_calls.1.tool_call.function.name"], "read");
  assert.equal(duration(chats[2]), 120_000);
});

test("replays parallel tool calls with their own durations, errors and IO", async () => {
  const { ms, duration, byName } = await replayFixture();
  const [scan] = byName("execute_tool mcp__scan");
  const [read] = byName("execute_tool read");
  assert.equal(ms(scan), T0 + 4_000);
  assert.equal(duration(scan), 60_000);
  assert.equal(duration(read), 10);
  assert.equal(scan.attributes["input.value"], JSON.stringify({ hours: 24 }));
  assert.equal(scan.attributes["output.value"], "login expired");
  assert.equal(scan.status.code, SpanStatusCode.ERROR);
  assert.equal(read.status.code, SpanStatusCode.UNSET);
});

test("applies system prompt patches and compaction to later LLM inputs", async () => {
  const { byName } = await replayFixture();
  const writing = byName("chat deepseek-v4-pro")[2];
  assert.equal(writing.attributes["llm.input_messages.0.message.content"], "You track competitors.\n\n<tools/>\n\n<skills/>");
  assert.equal(writing.attributes["llm.input_messages.1.message.content"], "[compaction summary]\n扫描了 37 个站点");
  assert.equal(writing.attributes["llm.input_messages.2.message.content"], "3 条待确认");
  assert.equal(writing.attributes["llm.input_messages.3.message.content"], "确认，开始写作");
  assert.equal(writing.attributes["llm.input_messages.4.message.role"], undefined);
});

test("finds sessions by project directory, id prefix or --latest", () => {
  assert.equal(projectSessionDir("/Users/bytedance/Desktop/agent", "/Users/bytedance"),
    "/Users/bytedance/.pi/agent/sessions/--Users-bytedance-Desktop-agent--");

  const dir = mkdtempSync(join(tmpdir(), "pi-sessions-"));
  const older = join(dir, "2026-11-05T01-00-00-000Z_aaaa1111.jsonl");
  const newer = join(dir, "2026-11-06T01-00-00-000Z_bbbb2222.jsonl");
  writeFileSync(older, sessionFixture());
  writeFileSync(newer, sessionFixture());
  utimesSync(older, new Date(T0), new Date(T0));
  assert.deepEqual(resolveSessionFiles(["--latest"], "/x", dir), [newer]);
  assert.deepEqual(resolveSessionFiles([], "/x", dir), [newer]);
  assert.deepEqual(resolveSessionFiles(["aaaa"], "/x", dir), [older]);
  assert.throws(() => resolveSessionFiles(["zzzz"], "/x", dir), /No session matching/);
});
