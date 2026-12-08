import assert from "node:assert/strict";
import test from "node:test";

import type { AgentMessage } from "@earendil-works/pi-agent-core";
import { InMemorySpanExporter, SimpleSpanProcessor, TracerProvider } from "@opentelemetry/sdk-trace";

import { instrumentAgent, type InstrumentAgentOptions } from "../src/telemetry/instrument-agent.js";
import {
  inputMessageAttributes,
  openInferenceProvider,
  parseOpenInferenceCompat,
} from "../src/telemetry/openinference.js";
import { assistantMessage, FakeAgent, userMessage } from "./helpers/fake-agent.js";

async function runToolLoop(options: Partial<InstrumentAgentOptions> = {}) {
  const exporter = new InMemorySpanExporter();
  const provider = new TracerProvider({ spanProcessors: [new SimpleSpanProcessor({ exporter })] });
  const agent = new FakeAgent();
  const dispose = instrumentAgent(agent, {
    agentName: "competitor-tracker",
    tracer: provider.getTracer("test"),
    ...options,
  });

  await agent.emit({ type: "agent_start" });
  const prompt = userMessage("/daily-competitor 24");
  await agent.emit({ type: "message_start", message: prompt });
  await agent.emit({ type: "message_end", message: prompt });
  await agent.emit({ type: "turn_start" });
  const first = assistantMessage({
    stopReason: "toolUse",
    input: 100,
    output: 30,
    cacheRead: 20,
    cacheWrite: 5,
    reasoning: 8,
    content: [
      { type: "text", text: "先扫描" },
      { type: "toolCall", id: "call-1", name: "scan_competitor_updates", arguments: { hours: 24 } },
    ],
  });
  await agent.emit({ type: "message_start", message: first });
  await agent.emit({ type: "message_end", message: first });
  await agent.emit({
    type: "tool_execution_start",
    toolCallId: "call-1",
    toolName: "scan_competitor_updates",
    args: { hours: 24 },
  });
  const toolResult = { content: [{ type: "text", text: "scan.json" }], details: {}, isError: false };
  await agent.emit({
    type: "tool_execution_end",
    toolCallId: "call-1",
    toolName: "scan_competitor_updates",
    result: toolResult,
    isError: false,
  });
  agent.state.messages = [...agent.state.messages, {
    role: "toolResult",
    toolCallId: "call-1",
    toolName: "scan_competitor_updates",
    content: [{ type: "text", text: "scan.json" }],
    isError: false,
    timestamp: Date.now(),
  } as AgentMessage];
  await agent.emit({ type: "turn_start" });
  const second = assistantMessage({
    stopReason: "stop",
    input: 200,
    output: 40,
    content: [{ type: "text", text: "今日 3 条入选" }],
  });
  await agent.emit({ type: "message_start", message: second });
  await agent.emit({ type: "message_end", message: second });
  await agent.emit({ type: "agent_end", messages: [first, second] });

  await provider.forceFlush();
  const spans = exporter.getFinishedSpans();
  dispose();
  await provider.shutdown();
  return {
    invoke: spans.find((span) => span.name.startsWith("invoke_agent"))!,
    chats: spans.filter((span) => span.name.startsWith("chat")),
    tool: spans.find((span) => span.name.startsWith("execute_tool"))!,
  };
}

test("adds OpenInference span kinds, model, token and tool attributes by default", async () => {
  const { invoke, chats, tool } = await runToolLoop();

  assert.equal(invoke.attributes["openinference.span.kind"], "AGENT");
  assert.equal(invoke.attributes["agent.name"], "competitor-tracker");
  assert.equal(invoke.attributes["session.id"], "conversation-123");

  assert.equal(chats.length, 2);
  const [first] = chats;
  assert.equal(first.attributes["openinference.span.kind"], "LLM");
  assert.equal(first.attributes["session.id"], "conversation-123");
  assert.equal(first.attributes["llm.model_name"], "claude-test");
  assert.equal(first.attributes["llm.provider"], "anthropic");
  assert.deepEqual(JSON.parse(first.attributes["llm.invocation_parameters"] as string), {
    max_tokens: 4096,
    temperature: 0.2,
  });
  assert.equal(first.attributes["llm.token_count.prompt"], 125);
  assert.equal(first.attributes["llm.token_count.completion"], 30);
  assert.equal(first.attributes["llm.token_count.total"], 155);
  assert.equal(first.attributes["llm.token_count.prompt_details.cache_read"], 20);
  assert.equal(first.attributes["llm.token_count.prompt_details.cache_write"], 5);
  assert.equal(first.attributes["llm.token_count.completion_details.reasoning"], 8);
  assert.ok(Math.abs((first.attributes["llm.cost.prompt"] as number) - 0.013) < 1e-9);
  assert.equal(first.attributes["llm.cost.completion"], 0.02);
  assert.equal(first.attributes["llm.cost.total"], 0.033);

  assert.equal(tool.attributes["openinference.span.kind"], "TOOL");
  assert.equal(tool.attributes["tool.name"], "scan_competitor_updates");
  assert.equal(tool.attributes["tool.id"], "call-1");

  // GenAI attributes remain the source of truth alongside the aliases.
  assert.equal(first.attributes["gen_ai.usage.input_tokens"], 125);
  assert.equal(tool.attributes["gen_ai.tool.name"], "scan_competitor_updates");
});

test("does not write any content-bearing OpenInference attributes while content capture is off", async () => {
  const { invoke, chats, tool } = await runToolLoop({ captureMessageContent: false });
  for (const span of [invoke, ...chats, tool]) {
    for (const key of Object.keys(span.attributes)) {
      assert.ok(!key.startsWith("input.") && !key.startsWith("output."), `${span.name} leaked ${key}`);
      assert.ok(!key.startsWith("llm.input_messages") && !key.startsWith("llm.output_messages"), `${span.name} leaked ${key}`);
    }
  }
});

test("records trace IO, flattened messages and tool IO when content capture is on", async () => {
  const { invoke, chats, tool } = await runToolLoop({ captureMessageContent: true });

  assert.equal(invoke.attributes["input.value"], "/daily-competitor 24");
  assert.equal(invoke.attributes["input.mime_type"], "text/plain");
  assert.equal(invoke.attributes["output.value"], "今日 3 条入选");

  const [first, second] = chats;
  assert.equal(first.attributes["llm.input_messages.0.message.role"], "system");
  assert.equal(first.attributes["llm.input_messages.0.message.content"], "You track competitors.");
  assert.equal(first.attributes["llm.input_messages.1.message.role"], "user");
  assert.equal(first.attributes["llm.input_messages.1.message.content"], "/daily-competitor 24");
  assert.equal(first.attributes["llm.output_messages.0.message.role"], "assistant");
  assert.equal(first.attributes["llm.output_messages.0.message.content"], "先扫描");
  assert.equal(first.attributes["llm.output_messages.0.message.tool_calls.0.tool_call.id"], "call-1");
  assert.equal(
    first.attributes["llm.output_messages.0.message.tool_calls.0.tool_call.function.name"],
    "scan_competitor_updates",
  );
  assert.equal(
    first.attributes["llm.output_messages.0.message.tool_calls.0.tool_call.function.arguments"],
    JSON.stringify({ hours: 24 }),
  );

  assert.deepEqual(JSON.parse(first.attributes["output.value"] as string), {
    text: "先扫描",
    tool_calls: [{ name: "scan_competitor_updates", arguments: { hours: 24 } }],
  });
  assert.equal(second.attributes["output.value"], "今日 3 条入选");
  assert.equal(second.attributes["output.mime_type"], "text/plain");

  // Second LLM call sees: system, user, assistant(tool call), tool result.
  assert.equal(second.attributes["llm.input_messages.2.message.role"], "assistant");
  assert.equal(second.attributes["llm.input_messages.3.message.role"], "tool");
  assert.equal(second.attributes["llm.input_messages.3.message.tool_call_id"], "call-1");
  assert.equal(second.attributes["llm.input_messages.3.message.content"], "scan.json");

  assert.equal(tool.attributes["input.value"], JSON.stringify({ hours: 24 }));
  assert.equal(tool.attributes["input.mime_type"], "application/json");
  assert.equal(tool.attributes["output.value"], "scan.json");
  assert.equal(tool.attributes["output.mime_type"], "text/plain");
});

test("can be switched off, leaving only GenAI attributes", async () => {
  const { invoke, chats, tool } = await runToolLoop({ openInference: false, captureMessageContent: true });
  for (const span of [invoke, ...chats, tool]) {
    for (const key of Object.keys(span.attributes)) {
      assert.ok(key.startsWith("gen_ai.") || key.startsWith("app.gen_ai.") || key === "error.type", `${span.name} has ${key}`);
    }
  }
  assert.equal(chats[0].attributes["gen_ai.usage.input_tokens"], 125);
});

test("parses OTEL_OPENINFERENCE_COMPAT as on unless explicitly false", () => {
  assert.equal(parseOpenInferenceCompat(undefined), true);
  assert.equal(parseOpenInferenceCompat("true"), true);
  assert.equal(parseOpenInferenceCompat("FALSE"), false);
  assert.equal(parseOpenInferenceCompat("false"), false);
});

test("maps Pi providers to OpenInference provider names", () => {
  assert.equal(openInferenceProvider("anthropic"), "anthropic");
  assert.equal(openInferenceProvider("openai"), "openai");
  assert.equal(openInferenceProvider("amazon-bedrock"), "aws");
  assert.equal(openInferenceProvider("google-vertex"), "google");
});

test("keeps the system prompt and newest messages within the attribute budget", () => {
  const messages = Array.from({ length: 100 }, (_, index) => userMessage(`msg-${index}`));
  const attributes = inputMessageAttributes("system prompt", messages, 1024, 20);

  const keys = Object.keys(attributes).filter((key) => key.startsWith("llm.input_messages."));
  assert.ok(keys.length <= 20);
  assert.equal(attributes["llm.input_messages.0.message.role"], "system");
  // 20 attrs = system(2) + 9 user messages(2 each); the newest one must be last.
  assert.equal(attributes["llm.input_messages.9.message.content"], "msg-99");
  assert.equal(attributes["llm.input_messages.1.message.content"], "msg-91");
  assert.equal(attributes["app.openinference.input_messages.dropped"], 91);
});

test("truncates long message content by UTF-8 bytes", () => {
  const attributes = inputMessageAttributes("", [userMessage("竞对".repeat(200))], 64);
  const content = attributes["llm.input_messages.0.message.content"] as string;
  assert.ok(Buffer.byteLength(content, "utf8") <= 64);
  assert.ok(content.endsWith("…"));
});

test("a long captured run stays under the default 128 span attribute limit", async () => {
  const exporter = new InMemorySpanExporter();
  const provider = new TracerProvider({ spanProcessors: [new SimpleSpanProcessor({ exporter })] });
  const agent = new FakeAgent();
  agent.state.messages = Array.from({ length: 200 }, (_, index) => userMessage(`history-${index}`));
  instrumentAgent(agent, { agentName: "competitor-tracker", tracer: provider.getTracer("test"), captureMessageContent: true });

  await agent.emit({ type: "agent_start" });
  await agent.emit({ type: "turn_start" });
  const reply = assistantMessage({ stopReason: "stop", input: 1, output: 1, cacheRead: 1, cacheWrite: 1, reasoning: 1 });
  await agent.emit({ type: "message_start", message: reply });
  await agent.emit({ type: "message_end", message: reply });
  await agent.emit({ type: "agent_end", messages: [reply] });
  await provider.forceFlush();

  const chat = exporter.getFinishedSpans().find((span) => span.name.startsWith("chat"))!;
  assert.ok(Object.keys(chat.attributes).length <= 128, `chat span has ${Object.keys(chat.attributes).length} attributes`);
  assert.equal(chat.droppedAttributesCount, 0);
  assert.ok(chat.attributes["llm.token_count.total"] !== undefined);
  await provider.shutdown();
});
