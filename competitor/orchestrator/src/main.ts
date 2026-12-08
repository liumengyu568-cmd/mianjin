import process from "node:process";
import { pathToFileURL } from "node:url";

import type { Agent } from "@earendil-works/pi-agent-core";
import {
  createAgentSession,
  createCodemodeExtension,
  createMcpExtension,
  createToolSearchExtension,
  DefaultResourceLoader,
  getAgentDir,
  SettingsManager,
  type AgentSessionEvent,
} from "@earendil-works/pi-coding-agent";

import { instrumentAgent, setupTracing, type InstrumentAgentOptions, type TracingHandle } from "./telemetry/index.js";
import { markRunnerInstrumented } from "./telemetry/pi-extension.js";

export interface RunnerOptions {
  prompt: string;
  cwd: string;
}

export interface RunnerSession {
  readonly agent: Agent;
  readonly sessionId: string;
  bindExtensions(bindings: Record<string, never>): Promise<void>;
  subscribe(listener: (event: AgentSessionEvent) => void): () => void;
  prompt(value: string): Promise<void>;
  abort(): Promise<void> | void;
  dispose(): void;
}

export interface RunnerDependencies {
  createSession(cwd: string): Promise<RunnerSession>;
  setupTracing(): TracingHandle;
  instrumentAgent(agent: Agent, options: InstrumentAgentOptions): () => void;
  write(value: string): void;
  warn?(message: string, error?: unknown): void;
}

export function parseRunnerArgs(args: string[], defaultCwd = process.cwd()): RunnerOptions {
  let cwd = defaultCwd;
  let namedPrompt: string | undefined;
  const positional: string[] = [];

  for (let index = 0; index < args.length; index += 1) {
    const value = args[index];
    if (value === "--prompt") {
      namedPrompt = args[++index];
      if (!namedPrompt) throw new Error("--prompt requires a value");
    } else if (value === "--cwd") {
      cwd = args[++index];
      if (!cwd) throw new Error("--cwd requires a value");
    } else if (value.startsWith("--")) {
      throw new Error(`Unknown option: ${value}`);
    } else {
      positional.push(value);
    }
  }

  if (namedPrompt && positional.length > 0) {
    throw new Error("Use either --prompt or a positional prompt, not both");
  }
  const prompt = namedPrompt ?? positional.join(" ").trim();
  if (!prompt) throw new Error("A prompt is required");
  return { prompt, cwd };
}

async function createProjectSession(cwd: string): Promise<RunnerSession> {
  const resourceLoader = new DefaultResourceLoader({
    cwd,
    agentDir: getAgentDir(),
    extensionFactories: [
      createCodemodeExtension({ mode: "on" }),
      createToolSearchExtension(),
      createMcpExtension(),
    ],
  });
  await resourceLoader.reload();
  const settingsManager = SettingsManager.create(cwd);
  const { session } = await createAgentSession({ cwd, resourceLoader, settingsManager });
  return session;
}

const defaultDependencies: RunnerDependencies = {
  createSession: createProjectSession,
  setupTracing,
  instrumentAgent,
  write: (value) => process.stdout.write(value),
  warn: (message, error) => console.warn(message, error),
};

export async function runAgent(
  options: RunnerOptions,
  dependencies: RunnerDependencies = defaultDependencies,
): Promise<void> {
  const warn = dependencies.warn ?? ((message: string, error?: unknown) => console.warn(message, error));
  let tracing: TracingHandle | undefined;
  let session: RunnerSession | undefined;
  let disposeInstrumentation: (() => void) | undefined;
  let unsubscribeOutput: (() => void) | undefined;
  const abort = (): void => { void session?.abort(); };

  try {
    tracing = dependencies.setupTracing();
  } catch (error) {
    warn("[telemetry] setup failed", error);
  }

  // The project's .pi/extensions/otel-tracing.ts also loads in SDK sessions; the Runner
  // instruments the agent directly, so tell the extension to stay idle (no duplicate spans).
  markRunnerInstrumented();
  try {
    session = await dependencies.createSession(options.cwd);
    try {
      const instrumentationOptions: InstrumentAgentOptions = {
        agentName: "competitor-tracker",
        agentId: process.env.OTEL_GENAI_AGENT_ID,
        conversationId: () => session?.sessionId,
      };
      if (tracing) instrumentationOptions.tracer = tracing.tracer;
      disposeInstrumentation = dependencies.instrumentAgent(session.agent, instrumentationOptions);
    } catch (error) {
      warn("[telemetry] instrumentation failed", error);
    }
    await session.bindExtensions({});
    unsubscribeOutput = session.subscribe((event) => {
      if (event.type === "message_update" && event.assistantMessageEvent.type === "text_delta") {
        dependencies.write(event.assistantMessageEvent.delta);
      }
    });
    process.once("SIGINT", abort);
    process.once("SIGTERM", abort);
    await session.prompt(options.prompt);
    dependencies.write("\n");
  } finally {
    process.off("SIGINT", abort);
    process.off("SIGTERM", abort);
    unsubscribeOutput?.();
    disposeInstrumentation?.();
    session?.dispose();
    if (tracing) {
      try {
        await tracing.shutdown();
      } catch (error) {
        warn("[telemetry] shutdown failed", error);
      }
    }
  }
}

async function main(): Promise<void> {
  const options = parseRunnerArgs(process.argv.slice(2));
  await runAgent(options);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch((error) => {
    console.error(error instanceof Error ? error.message : String(error));
    process.exitCode = 1;
  });
}
