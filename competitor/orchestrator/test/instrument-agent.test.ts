import assert from "node:assert/strict";
import test from "node:test";

import { SpanKind, SpanStatusCode } from "@opentelemetry/api";
import {
  InMemorySpanExporter,
  SimpleSpanProcessor,
  TracerProvider,
} from "@opentelemetry/sdk-trace";

import { instrumentAgent } from "../src/telemetry/instrument-agent.js";
import { assistantMessage, FakeAgent, userMessage } from "./helpers/fake-agent.js";

test("records two chat calls and one tool call under one agent invocation", async () => {
  const exporter = new InMemorySpanExporter();
  const provider = new TracerProvider({
    spanProcessors: [new SimpleSpanProcessor({ exporter })],
  });
  const tracer = provider.getTracer("test");
  const agent = new FakeAgent();
  const dispose = instrumentAgent(agent, {
    agentName: "competitor-tracker",
    tracer,
  });

  await agent.emit({ type: "agent_start" });
  await agent.emit({ type: "turn_start" });
  await agent.emit({ type: "message_start", message: userMessage("scan competitors") });
  await agent.emit({ type: "message_end", message: userMessage("scan competitors") });

  const first = assistantMessage({
    stopReason: "toolUse",
    input: 100,
    output: 30,
    cacheRead: 20,
    cacheWrite: 5,
    reasoning: 8,
    responseModel: "claude-test-20261105",
    content: [{ type: "toolCall", id: "call-1", name: "scan_competitor_updates", arguments: { hours: 24 } }],
  });
  await agent.emit({ type: "message_start", message: first });
  await agent.emit({ type: "message_end", message: first });
  await agent.emit({
    type: "tool_execution_start",
    toolCallId: "call-1",
    toolName: "scan_competitor_updates",
    args: { hours: 24 },
  });
  await agent.emit({
    type: "tool_execution_end",
    toolCallId: "call-1",
    toolName: "scan_competitor_updates",
    result: { content: [{ type: "text", text: "scan.json" }], details: {}, isError: false },
    isError: false,
    durationMs: 50,
  });

  await agent.emit({ type: "turn_start" });
  const second = assistantMessage({ stopReason: "stop", input: 200, output: 40 });
  await agent.emit({ type: "message_start", message: second });
  await agent.emit({ type: "message_end", message: second });
  await agent.emit({ type: "turn_end", message: second, toolResults: [] });
  await agent.emit({ type: "agent_end", messages: [first, second] });

  await provider.forceFlush();
  const spans = exporter.getFinishedSpans();
  assert.equal(spans.length, 4);

  const invoke = spans.find((span) => span.name === "invoke_agent competitor-tracker");
  const chats = spans.filter((span) => span.name === "chat claude-test");
  const tool = spans.find((span) => span.name === "execute_tool scan_competitor_updates");

  assert.ok(invoke);
  assert.equal(invoke.kind, SpanKind.INTERNAL);
  assert.equal(invoke.attributes["gen_ai.operation.name"], "invoke_agent");
  assert.equal(invoke.attributes["gen_ai.agent.name"], "competitor-tracker");
  assert.equal(invoke.attributes["gen_ai.conversation.id"], "conversation-123");

  assert.equal(chats.length, 2);
  assert.equal(chats[0].kind, SpanKind.CLIENT);
  assert.equal(chats[0].attributes["gen_ai.provider.name"], "anthropic");
  assert.equal(chats[0].attributes["gen_ai.request.model"], "claude-test");
  assert.equal(chats[0].attributes["gen_ai.response.model"], "claude-test-20261105");
  assert.deepEqual(chats[0].attributes["gen_ai.response.finish_reasons"], ["tool_calls"]);
  assert.equal(chats[0].attributes["gen_ai.usage.input_tokens"], 125);
  assert.equal(chats[0].attributes["gen_ai.usage.output_tokens"], 30);
  assert.equal(chats[0].attributes["gen_ai.usage.cache_read.input_tokens"], 20);
  assert.equal(chats[0].attributes["gen_ai.usage.cache_creation.input_tokens"], 5);
  assert.equal(chats[0].attributes["gen_ai.usage.reasoning.output_tokens"], 8);
  assert.equal(chats[0].attributes["gen_ai.input.messages"], undefined);
  assert.equal(chats[0].attributes["gen_ai.output.messages"], undefined);

  assert.ok(tool);
  assert.equal(tool.kind, SpanKind.INTERNAL);
  assert.equal(tool.attributes["gen_ai.tool.call.id"], "call-1");
  assert.equal(tool.attributes["gen_ai.tool.type"], "extension");

  for (const child of [...chats, tool]) {
    assert.equal(child.parentSpanContext?.spanId, invoke.spanContext().spanId);
    assert.equal(child.spanContext().traceId, invoke.spanContext().traceId);
  }

  dispose();
  await provider.shutdown();
});

test("captures and byte-truncates message and tool content only when enabled", async () => {
  const exporter = new InMemorySpanExporter();
  const provider = new TracerProvider({ spanProcessors: [new SimpleSpanProcessor({ exporter })] });
  const agent = new FakeAgent();
  instrumentAgent(agent, {
    agentName: "competitor-tracker",
    tracer: provider.getTracer("test"),
    captureMessageContent: true,
    contentMaxBytes: 96,
  });

  await agent.emit({ type: "agent_start" });
  await agent.emit({ type: "turn_start" });
  const input = userMessage(`中文输入${"很长".repeat(80)}`);
  await agent.emit({ type: "message_start", message: input });
  await agent.emit({ type: "message_end", message: input });
  const output = assistantMessage({
    stopReason: "toolUse",
    input: 10,
    output: 5,
    content: [{
      type: "toolCall",
      id: "content-call",
      name: "scan_competitor_updates",
      arguments: { query: `竞对${"内容".repeat(80)}` },
    }],
  });
  await agent.emit({ type: "message_start", message: output });
  await agent.emit({ type: "message_end", message: output });
  await agent.emit({
    type: "tool_execution_start",
    toolCallId: "content-call",
    toolName: "scan_competitor_updates",
    args: { query: `竞对${"内容".repeat(80)}` },
  });
  await agent.emit({
    type: "tool_execution_end",
    toolCallId: "content-call",
    toolName: "scan_competitor_updates",
    result: { content: [{ type: "text", text: `结果${"正文".repeat(80)}` }], details: {} },
    isError: false,
  });
  await agent.emit({ type: "agent_end", messages: [output] });

  await provider.forceFlush();
  const spans = exporter.getFinishedSpans();
  const chat = spans.find((span) => span.name === "chat claude-test");
  const tool = spans.find((span) => span.name === "execute_tool scan_competitor_updates");
  assert.ok(chat);
  assert.ok(tool);

  for (const key of ["gen_ai.system_instructions", "gen_ai.input.messages", "gen_ai.output.messages"] as const) {
    assert.equal(typeof chat.attributes[key], "string");
    assert.ok(Buffer.byteLength(chat.attributes[key] as string, "utf8") <= 96);
  }
  assert.equal(chat.attributes["app.gen_ai.input.messages.truncated"], true);
  assert.equal(chat.attributes["app.gen_ai.output.messages.truncated"], true);
  assert.equal(tool.attributes["app.gen_ai.tool.call.arguments.truncated"], true);
  assert.equal(tool.attributes["app.gen_ai.tool.call.result.truncated"], true);
  assert.ok(Buffer.byteLength(tool.attributes["gen_ai.tool.call.arguments"] as string, "utf8") <= 96);
  assert.ok(Buffer.byteLength(tool.attributes["gen_ai.tool.call.result"] as string, "utf8") <= 96);

  await provider.shutdown();
});

test("records a tool error without throwing into the agent", async () => {
  const exporter = new InMemorySpanExporter();
  const provider = new TracerProvider({ spanProcessors: [new SimpleSpanProcessor({ exporter })] });
  const agent = new FakeAgent();
  instrumentAgent(agent, { agentName: "competitor-tracker", tracer: provider.getTracer("test") });

  await agent.emit({ type: "agent_start" });
  await agent.emit({
    type: "tool_execution_start",
    toolCallId: "failed-call",
    toolName: "scan_competitor_updates",
    args: { hours: 24 },
  });
  await agent.emit({
    type: "tool_execution_end",
    toolCallId: "failed-call",
    toolName: "scan_competitor_updates",
    result: { content: [{ type: "text", text: "browser login expired" }], details: {}, isError: true },
    isError: true,
  });
  await agent.emit({ type: "agent_end", messages: [] });

  await provider.forceFlush();
  const tool = exporter.getFinishedSpans().find((span) => span.name === "execute_tool scan_competitor_updates");
  assert.ok(tool);
  assert.equal(tool.status.code, SpanStatusCode.ERROR);
  assert.equal(tool.attributes["error.type"], "tool_error");
  assert.ok(tool.events.some((event) => event.name === "exception"));

  await provider.shutdown();
});

test("closes open chat and tool spans when the agent is aborted", async () => {
  const exporter = new InMemorySpanExporter();
  const provider = new TracerProvider({ spanProcessors: [new SimpleSpanProcessor({ exporter })] });
  const agent = new FakeAgent();
  instrumentAgent(agent, { agentName: "competitor-tracker", tracer: provider.getTracer("test") });

  await agent.emit({ type: "agent_start" });
  await agent.emit({ type: "turn_start" });
  await agent.emit({
    type: "tool_execution_start",
    toolCallId: "open-call",
    toolName: "scan_competitor_updates",
    args: { hours: 72 },
  });
  agent.abort();
  await provider.forceFlush();
  const childrenAfterAbort = exporter.getFinishedSpans();
  assert.equal(childrenAfterAbort.length, 2);
  assert.ok(childrenAfterAbort.every((span) => span.attributes["error.type"] === "aborted"));

  const aborted = assistantMessage({
    stopReason: "aborted",
    input: 0,
    output: 0,
    errorMessage: "cancelled",
  });
  await agent.emit({ type: "agent_end", messages: [aborted] });

  await provider.forceFlush();
  const spans = exporter.getFinishedSpans();
  assert.equal(spans.length, 3);
  assert.deepEqual(
    spans.map((span) => span.attributes["error.type"]).sort(),
    ["aborted", "aborted", "aborted"],
  );
  assert.ok(spans.every((span) => span.ended));

  await provider.shutdown();
});
