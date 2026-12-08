/**
 * Pi extension that traces interactive `pi` sessions with the same instrumentation the
 * SDK Runner uses. Loaded from `.pi/extensions/otel-tracing.ts`.
 *
 * Every prompt you send in the TUI becomes one `invoke_agent` trace (LLM calls and tool
 * calls as children). All traces of one Pi session share `session.id`, so Phoenix's
 * Sessions view shows the scan → classify → confirm → write flow as one conversation.
 */
import type { AgentEvent, AgentMessage, AgentState } from "@earendil-works/pi-agent-core";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

import { instrumentAgent, type InstrumentableAgent } from "./instrument-agent.js";
import { setupTracing, type TracingHandle } from "./setup.js";

const RUNNER_MARKER = Symbol.for("competitor-tracker.otel.runner-instrumented");
const DEFAULT_ENDPOINT = "http://localhost:6006";
const DEFAULT_NAME = "competitor-tracker";

type Listener = (event: AgentEvent, signal: AbortSignal) => void | Promise<void>;

/** The SDK Runner instruments the agent itself; it calls this so the extension stays idle. */
export function markRunnerInstrumented(): void {
  (globalThis as Record<symbol, unknown>)[RUNNER_MARKER] = true;
}

function runnerInstrumented(): boolean {
  return (globalThis as Record<symbol, unknown>)[RUNNER_MARKER] === true;
}

export function tracingDisabled(env: NodeJS.ProcessEnv = process.env): boolean {
  return env.PI_OTEL_TRACING?.toLowerCase() === "false" || env.OTEL_SDK_DISABLED?.toLowerCase() === "true";
}

/**
 * Fills in local-Phoenix defaults for anything the user has not configured, so starting
 * `pi` in this project is enough. Explicit OTEL_* variables always win.
 */
export function applyPhoenixDefaults(env: NodeJS.ProcessEnv = process.env): void {
  if (!env.OTEL_EXPORTER_OTLP_ENDPOINT && !env.OTEL_EXPORTER_OTLP_TRACES_ENDPOINT) {
    env.OTEL_EXPORTER_OTLP_ENDPOINT = DEFAULT_ENDPOINT;
  }
  env.OTEL_SERVICE_NAME ??= DEFAULT_NAME;
  const resource = env.OTEL_RESOURCE_ATTRIBUTES ?? "";
  if (!resource.split(",").some((pair) => pair.trim().startsWith("openinference.project.name="))) {
    const project = `openinference.project.name=${DEFAULT_NAME}`;
    env.OTEL_RESOURCE_ATTRIBUTES = resource ? `${resource},${project}` : project;
  }
}

class ExtensionAgentFacade implements InstrumentableAgent {
  private readonly listeners = new Set<Listener>();
  private readonly idleSignal = new AbortController().signal;
  private messages: AgentMessage[] = [];
  ctx?: ExtensionContext;

  get sessionId(): string | undefined {
    return this.ctx?.sessionManager.getSessionId();
  }

  get state(): AgentState {
    const ctx = this.ctx;
    let systemPrompt = "";
    try {
      systemPrompt = ctx?.getSystemPrompt() ?? "";
    } catch {
      // The context can be invalidated during shutdown; content capture just goes without it.
    }
    return {
      model: ctx?.model ?? { id: "unknown", provider: "unknown", maxTokens: 0 },
      systemPrompt,
      messages: this.messages,
    } as unknown as AgentState;
  }

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  setMessages(messages: AgentMessage[]): void {
    this.messages = messages;
  }

  appendMessage(message: AgentMessage): void {
    this.messages = [...this.messages, message];
  }

  emit(event: AgentEvent, ctx: ExtensionContext): void {
    this.ctx = ctx;
    const signal = ctx.signal ?? this.idleSignal;
    for (const listener of this.listeners) void listener(event, signal);
  }
}

export interface OtelExtensionDependencies {
  setupTracing(): TracingHandle;
  instrumentAgent: typeof instrumentAgent;
}

const defaultDependencies: OtelExtensionDependencies = { setupTracing, instrumentAgent };

export function createOtelTracingExtension(dependencies: OtelExtensionDependencies = defaultDependencies) {
  return function otelTracingExtension(pi: ExtensionAPI): void {
    const facade = new ExtensionAgentFacade();
    let tracing: TracingHandle | undefined;
    let dispose: (() => void) | undefined;
    // Pi CLI output owns the terminal; telemetry problems must never print into the TUI.
    const quiet = { warn: () => undefined };

    const active = (): boolean => dispose !== undefined;
    const forward = (event: AgentEvent, ctx: ExtensionContext): void => {
      if (active()) facade.emit(event, ctx);
    };

    pi.on("session_start", (_event, ctx) => {
      if (active() || runnerInstrumented() || tracingDisabled()) return;
      try {
        applyPhoenixDefaults();
        tracing = dependencies.setupTracing();
        facade.ctx = ctx;
        facade.setMessages([]);
        dispose = dependencies.instrumentAgent(facade, {
          agentName: DEFAULT_NAME,
          agentId: process.env.OTEL_GENAI_AGENT_ID,
          conversationId: () => facade.sessionId,
          tracer: tracing.tracer,
          logger: quiet,
        });
        if (ctx.hasUI) ctx.ui.setStatus("otel", "trace → Phoenix");
      } catch {
        dispose = undefined;
      }
    });

    pi.on("agent_start", (event, ctx) => forward(event as AgentEvent, ctx));
    pi.on("turn_start", (event, ctx) => forward(event as AgentEvent, ctx));
    pi.on("context", (event) => {
      // Snapshot of what this model request will see; read again at message_start.
      if (active()) facade.setMessages(event.messages);
      return undefined;
    });
    pi.on("message_start", (event, ctx) => forward(event as AgentEvent, ctx));
    pi.on("message_end", (event, ctx) => {
      if (!active()) return undefined;
      facade.appendMessage(event.message);
      forward(event as AgentEvent, ctx);
      return undefined;
    });
    pi.on("tool_execution_start", (event, ctx) => forward(event as AgentEvent, ctx));
    pi.on("tool_execution_end", (event, ctx) => forward(event as AgentEvent, ctx));
    pi.on("agent_end", (event, ctx) => forward(event as AgentEvent, ctx));

    pi.on("agent_settled", async () => {
      // Make the finished prompt show up in Phoenix right away instead of on the next batch.
      try {
        await tracing?.flush();
      } catch {
        // Exporter errors (e.g. Phoenix not running) are not the user's problem mid-session.
      }
    });

    pi.on("session_shutdown", async (event) => {
      if (!active()) return;
      dispose?.();
      dispose = undefined;
      try {
        if (event.reason === "quit") await tracing?.shutdown();
        else await tracing?.flush();
      } catch {
        // Ignore export failures on exit.
      }
    });
  };
}

export default createOtelTracingExtension();
