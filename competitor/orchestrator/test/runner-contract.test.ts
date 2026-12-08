import assert from "node:assert/strict";
import test from "node:test";

import { parseRunnerArgs, runAgent, type RunnerDependencies, type RunnerSession } from "../src/main.js";

test("parseRunnerArgs accepts positional and named prompts", () => {
  assert.deepEqual(parseRunnerArgs(["--prompt", "/daily-competitor 24"]), {
    prompt: "/daily-competitor 24",
    cwd: process.cwd(),
  });
  assert.deepEqual(parseRunnerArgs(["explain", "today's", "updates"]), {
    prompt: "explain today's updates",
    cwd: process.cwd(),
  });
  assert.throws(() => parseRunnerArgs([]), /prompt is required/i);
});

test("runAgent binds extensions and always disposes session and telemetry", async () => {
  const calls: string[] = [];
  const session = {
    agent: { state: {}, subscribe: () => () => {} },
    sessionId: "session-42",
    async bindExtensions() { calls.push("bind"); },
    subscribe() { calls.push("subscribe-output"); return () => calls.push("unsubscribe-output"); },
    async prompt(value: string) { calls.push(`prompt:${value}`); },
    abort() { calls.push("abort"); },
    dispose() { calls.push("dispose-session"); },
  } as unknown as RunnerSession;
  const dependencies: RunnerDependencies = {
    async createSession(cwd) {
      calls.push(`create:${cwd}`);
      return session;
    },
    setupTracing() {
      calls.push("setup-tracing");
      return { tracer: {} as never, async flush() {}, async shutdown() { calls.push("shutdown-tracing"); } };
    },
    instrumentAgent(_agent, options) {
      const conversationId = typeof options.conversationId === "function"
        ? options.conversationId()
        : options.conversationId;
      calls.push(`instrument:${options.agentName}:${conversationId}`);
      return () => calls.push("dispose-instrumentation");
    },
    write() {},
  };

  await runAgent({ prompt: "/daily-competitor 24", cwd: "/project" }, dependencies);

  assert.deepEqual(calls, [
    "setup-tracing",
    "create:/project",
    "instrument:competitor-tracker:session-42",
    "bind",
    "subscribe-output",
    "prompt:/daily-competitor 24",
    "unsubscribe-output",
    "dispose-instrumentation",
    "dispose-session",
    "shutdown-tracing",
  ]);
});

test("telemetry setup or instrumentation failures never stop the agent", async () => {
  const calls: string[] = [];
  const session = {
    agent: { state: {}, subscribe: () => () => {} },
    sessionId: "session-safe",
    async bindExtensions() { calls.push("bind"); },
    subscribe() { return () => {}; },
    async prompt(value: string) { calls.push(`prompt:${value}`); },
    abort() {},
    dispose() { calls.push("dispose-session"); },
  } as unknown as RunnerSession;

  await runAgent({ prompt: "keep running", cwd: "/project" }, {
    async createSession() { return session; },
    setupTracing() { throw new Error("otel unavailable"); },
    instrumentAgent() { throw new Error("subscriber unavailable"); },
    write() {},
    warn(message) { calls.push(`warn:${message}`); },
  });

  assert.ok(calls.includes("prompt:keep running"));
  assert.ok(calls.includes("dispose-session"));
  assert.ok(calls.includes("warn:[telemetry] setup failed"));
  assert.ok(calls.includes("warn:[telemetry] instrumentation failed"));
});

test("telemetry shutdown failures do not replace a successful agent result", async () => {
  const calls: string[] = [];
  const session = {
    agent: { state: {}, subscribe: () => () => {} },
    sessionId: "session-safe",
    async bindExtensions() {},
    subscribe() { return () => {}; },
    async prompt() { calls.push("prompt"); },
    abort() {},
    dispose() {},
  } as unknown as RunnerSession;

  await runAgent({ prompt: "keep running", cwd: "/project" }, {
    async createSession() { return session; },
    setupTracing() {
      return { tracer: {} as never, async flush() {}, async shutdown() { throw new Error("flush failed"); } };
    },
    instrumentAgent() { return () => {}; },
    write() {},
    warn(message) { calls.push(`warn:${message}`); },
  });

  assert.deepEqual(calls, ["prompt", "warn:[telemetry] shutdown failed"]);
});
