import assert from "node:assert/strict";
import test from "node:test";

import { InMemorySpanExporter, SimpleSpanProcessor, TracerProvider } from "@opentelemetry/sdk-trace";

import { instrumentAgent } from "../src/telemetry/instrument-agent.js";
import {
  applyPhoenixDefaults,
  createOtelTracingExtension,
  markRunnerInstrumented,
  tracingDisabled,
} from "../src/telemetry/pi-extension.js";
import { assistantMessage, userMessage } from "./helpers/fake-agent.js";

type Handler = (event: any, ctx: any) => unknown;

class FakePi {
  readonly handlers = new Map<string, Handler[]>();
  on(event: string, handler: Handler): () => void {
    this.handlers.set(event, [...(this.handlers.get(event) ?? []), handler]);
    return () => undefined;
  }
  async fire(event: { type: string; [key: string]: unknown }, ctx: unknown): Promise<unknown[]> {
    const results: unknown[] = [];
    for (const handler of this.handlers.get(event.type) ?? []) results.push(await handler(event, ctx));
    return results;
  }
}

function fakeContext() {
  const statuses: string[] = [];
  return {
    statuses,
    ctx: {
      hasUI: true,
      ui: { setStatus: (_key: string, text: string) => statuses.push(text) },
      sessionManager: { getSessionId: () => "pi-session-1" },
      model: { id: "deepseek-v4-pro", provider: "deepseek", maxTokens: 8192 },
      getSystemPrompt: () => "You track competitors.",
      signal: undefined,
    },
  };
}

function harness() {
  const exporter = new InMemorySpanExporter();
  const provider = new TracerProvider({ spanProcessors: [new SimpleSpanProcessor({ exporter })] });
  const calls: string[] = [];
  const pi = new FakePi();
  createOtelTracingExtension({
    setupTracing: () => ({
      tracer: provider.getTracer("test"),
      async flush() { calls.push("flush"); },
      async shutdown() { calls.push("shutdown"); },
    }),
    instrumentAgent: (agent, options) => instrumentAgent(agent, { ...options, captureMessageContent: true }),
  })(pi as never);
  return { exporter, provider, calls, pi };
}

async function runPrompt(pi: FakePi, ctx: unknown, prompt: string, reply: string) {
  const user = userMessage(prompt);
  await pi.fire({ type: "agent_start" }, ctx);
  await pi.fire({ type: "message_start", message: user }, ctx);
  await pi.fire({ type: "message_end", message: user }, ctx);
  await pi.fire({ type: "turn_start", turnIndex: 0, timestamp: Date.now() }, ctx);
  await pi.fire({ type: "context", messages: [user] }, ctx);
  const first = assistantMessage({
    stopReason: "toolUse",
    input: 10,
    output: 5,
    content: [{ type: "toolCall", id: `${prompt}-call`, name: "scan_competitor_updates", arguments: { hours: 24 } }],
  });
  await pi.fire({ type: "message_start", message: first }, ctx);
  await pi.fire({ type: "message_end", message: first }, ctx);
  await pi.fire({ type: "tool_execution_start", toolCallId: `${prompt}-call`, toolName: "scan_competitor_updates", args: { hours: 24 } }, ctx);
  await pi.fire({
    type: "tool_execution_end",
    toolCallId: `${prompt}-call`,
    toolName: "scan_competitor_updates",
    result: { content: [{ type: "text", text: "scan.json" }], details: {} },
    isError: false,
  }, ctx);
  await pi.fire({ type: "turn_start", turnIndex: 1, timestamp: Date.now() }, ctx);
  const second = assistantMessage({ stopReason: "stop", input: 20, output: 8, content: [{ type: "text", text: reply }] });
  await pi.fire({ type: "message_start", message: second }, ctx);
  await pi.fire({ type: "message_end", message: second }, ctx);
  await pi.fire({ type: "agent_end", messages: [user, first, second] }, ctx);
  await pi.fire({ type: "agent_settled", aborted: false }, ctx);
}

test("traces each interactive prompt as its own AGENT trace sharing the Pi session id", async () => {
  const { exporter, provider, calls, pi } = harness();
  const { ctx, statuses } = fakeContext();

  await pi.fire({ type: "session_start", reason: "startup" }, ctx);
  assert.deepEqual(statuses, ["trace → Phoenix"]);
  await runPrompt(pi, ctx, "/daily-competitor 24", "3 条待确认");
  await runPrompt(pi, ctx, "确认，开始写作", "写作完成");

  const spans = exporter.getFinishedSpans();
  const roots = spans.filter((span) => span.attributes["openinference.span.kind"] === "AGENT");
  assert.equal(roots.length, 2);
  assert.notEqual(roots[0].spanContext().traceId, roots[1].spanContext().traceId);
  assert.deepEqual(roots.map((span) => span.attributes["input.value"]), ["/daily-competitor 24", "确认，开始写作"]);
  assert.deepEqual(roots.map((span) => span.attributes["output.value"]), ["3 条待确认", "写作完成"]);
  for (const span of spans) assert.equal(span.attributes["session.id"], "pi-session-1");

  const llm = spans.filter((span) => span.attributes["openinference.span.kind"] === "LLM");
  assert.equal(llm.length, 4);
  // Request attributes come from ctx.model; the response message then reports the actual provider.
  assert.equal(llm[0].attributes["llm.provider"], "anthropic");
  assert.equal(llm[0].attributes["llm.invocation_parameters"], JSON.stringify({ max_tokens: 8192 }));
  assert.equal(llm[0].attributes["llm.input_messages.0.message.role"], "system");
  assert.equal(llm[0].attributes["llm.input_messages.1.message.content"], "/daily-competitor 24");

  const tools = spans.filter((span) => span.attributes["openinference.span.kind"] === "TOOL");
  assert.equal(tools.length, 2);
  assert.ok(tools.every((span) => span.attributes["output.value"] === "scan.json"));

  assert.deepEqual(calls, ["flush", "flush"]);
  await pi.fire({ type: "session_shutdown", reason: "quit" }, ctx);
  assert.deepEqual(calls, ["flush", "flush", "shutdown"]);
  await provider.shutdown();
});

test("flushes but keeps the exporter alive on /reload and /new", async () => {
  const { calls, pi, provider } = harness();
  const { ctx } = fakeContext();
  await pi.fire({ type: "session_start", reason: "startup" }, ctx);
  await pi.fire({ type: "session_shutdown", reason: "reload" }, ctx);
  assert.deepEqual(calls, ["flush"]);
  await provider.shutdown();
});

test("never alters context or message_end results", async () => {
  const { pi, provider } = harness();
  const { ctx } = fakeContext();
  await pi.fire({ type: "session_start", reason: "startup" }, ctx);
  await pi.fire({ type: "agent_start" }, ctx);
  assert.deepEqual(await pi.fire({ type: "context", messages: [userMessage("x")] }, ctx), [undefined]);
  assert.deepEqual(await pi.fire({ type: "message_end", message: userMessage("x") }, ctx), [undefined]);
  await provider.shutdown();
});

test("stays idle when disabled by PI_OTEL_TRACING=false", async () => {
  process.env.PI_OTEL_TRACING = "false";
  try {
    const { exporter, pi, calls, provider } = harness();
    const { ctx, statuses } = fakeContext();
    await pi.fire({ type: "session_start", reason: "startup" }, ctx);
    await runPrompt(pi, ctx, "hello", "hi");
    assert.equal(exporter.getFinishedSpans().length, 0);
    assert.deepEqual(statuses, []);
    assert.deepEqual(calls, []);
    await provider.shutdown();
  } finally {
    delete process.env.PI_OTEL_TRACING;
  }
});

test("parses the disable switches", () => {
  assert.equal(tracingDisabled({}), false);
  assert.equal(tracingDisabled({ PI_OTEL_TRACING: "FALSE" }), true);
  assert.equal(tracingDisabled({ OTEL_SDK_DISABLED: "true" }), true);
});

test("fills local Phoenix defaults without overriding explicit settings", () => {
  const empty: NodeJS.ProcessEnv = {};
  applyPhoenixDefaults(empty);
  assert.equal(empty.OTEL_EXPORTER_OTLP_ENDPOINT, "http://localhost:6006");
  assert.equal(empty.OTEL_SERVICE_NAME, "competitor-tracker");
  assert.equal(empty.OTEL_RESOURCE_ATTRIBUTES, "openinference.project.name=competitor-tracker");

  const custom: NodeJS.ProcessEnv = {
    OTEL_EXPORTER_OTLP_TRACES_ENDPOINT: "http://phoenix.internal:6006/v1/traces",
    OTEL_SERVICE_NAME: "mine",
    OTEL_RESOURCE_ATTRIBUTES: "deployment.environment=dev",
  };
  applyPhoenixDefaults(custom);
  assert.equal(custom.OTEL_EXPORTER_OTLP_ENDPOINT, undefined);
  assert.equal(custom.OTEL_SERVICE_NAME, "mine");
  assert.equal(custom.OTEL_RESOURCE_ATTRIBUTES, "deployment.environment=dev,openinference.project.name=competitor-tracker");

  const project: NodeJS.ProcessEnv = { OTEL_RESOURCE_ATTRIBUTES: "openinference.project.name=other" };
  applyPhoenixDefaults(project);
  assert.equal(project.OTEL_RESOURCE_ATTRIBUTES, "openinference.project.name=other");
});

// Keep last: the marker is process-wide by design.
test("stays idle inside the SDK Runner, which instruments the agent itself", async () => {
  markRunnerInstrumented();
  const { exporter, pi, provider } = harness();
  const { ctx } = fakeContext();
  await pi.fire({ type: "session_start", reason: "startup" }, ctx);
  await runPrompt(pi, ctx, "hello", "hi");
  assert.equal(exporter.getFinishedSpans().length, 0);
  await provider.shutdown();
});
