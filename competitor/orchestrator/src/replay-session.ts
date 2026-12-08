/**
 * Replays a saved Pi session file into OpenTelemetry / Phoenix with full content.
 *
 * Pi persists every session as JSONL (~/.pi/agent/sessions/--<cwd>--/<time>_<id>.jsonl),
 * including user prompts, assistant replies, tool calls and tool results. This rebuilds the
 * same span tree the live instrumentation produces (invoke_agent → chat / execute_tool),
 * with the original timestamps and message/tool content, so a run that was traced without
 * content capture can still be inspected afterwards.
 *
 * Usage:
 *   npm run replay -- --latest                # newest session of this project
 *   npm run replay -- <session-id-prefix>     # match by id
 *   npm run replay -- path/to/session.jsonl
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { join, resolve } from "node:path";
import process from "node:process";
import { pathToFileURL } from "node:url";

import type { AgentEvent, AgentMessage, AgentState } from "@earendil-works/pi-agent-core";
import type { AssistantMessage } from "@earendil-works/pi-ai";
import type { Tracer } from "@opentelemetry/api";

import { instrumentAgent, type InstrumentableAgent } from "./telemetry/instrument-agent.js";
import { applyPhoenixDefaults } from "./telemetry/pi-extension.js";
import { setupTracing } from "./telemetry/setup.js";

export const REPLAY_PROJECT = "competitor-tracker-replay";
const REPLAY_CONTENT_MAX_BYTES = 65_536;

interface RawEntry {
  type: string;
  id?: string;
  parentId?: string | null;
  timestamp: string;
  message?: Record<string, unknown>;
  summary?: string;
  firstKeptEntryId?: string;
  [key: string]: unknown;
}

export interface ParsedSession {
  id: string;
  cwd?: string;
  /** Entries of the active branch, root first. */
  entries: RawEntry[];
}

export function parseSession(text: string): ParsedSession {
  const lines = text.split("\n").filter((line) => line.trim());
  if (lines.length === 0) throw new Error("Empty session file");
  const header = JSON.parse(lines[0]) as RawEntry & { id: string; cwd?: string };
  if (header.type !== "session") throw new Error("Not a Pi session file: first line is not a session header");

  const entries = lines.slice(1).map((line) => JSON.parse(line) as RawEntry);
  const byId = new Map(entries.filter((entry) => entry.id).map((entry) => [entry.id!, entry]));
  const leaf = entries.at(-1);
  if (!leaf?.id || entries.some((entry) => entry.parentId === undefined)) {
    // Legacy (v1) linear file: no tree, keep file order.
    return { id: header.id, cwd: header.cwd, entries };
  }
  const branch: RawEntry[] = [];
  for (let entry: RawEntry | undefined = leaf; entry; entry = entry.parentId ? byId.get(entry.parentId) : undefined) {
    branch.unshift(entry);
  }
  return { id: header.id, cwd: header.cwd, entries: branch };
}

function time(entry: RawEntry): number {
  return Date.parse(entry.timestamp);
}

function systemPromptFrom(sections: Map<string, string>, legacy: string): string {
  return legacy || [...sections.values()].join("\n\n");
}

/** A stand-in agent whose state is rebuilt from the session as events are replayed. */
class ReplayAgent implements InstrumentableAgent {
  readonly sessionId: string;
  private listener?: (event: AgentEvent, signal: AbortSignal) => void | Promise<void>;
  private readonly signal = new AbortController().signal;
  model = { id: "unknown", provider: "unknown" } as AgentState["model"];
  systemPrompt = "";
  messages: AgentMessage[] = [];

  constructor(sessionId: string) {
    this.sessionId = sessionId;
  }

  get state(): AgentState {
    return { model: this.model, systemPrompt: this.systemPrompt, messages: this.messages } as unknown as AgentState;
  }

  subscribe(listener: (event: AgentEvent, signal: AbortSignal) => void | Promise<void>): () => void {
    this.listener = listener;
    return () => { this.listener = undefined; };
  }

  emit(event: unknown): void {
    void this.listener?.(event as AgentEvent, this.signal);
  }
}

export interface ReplayOptions {
  tracer: Tracer;
  agentName?: string;
  contentMaxBytes?: number;
}

export interface ReplaySummary {
  runs: number;
  llmCalls: number;
  toolCalls: number;
}

export function replaySession(session: ParsedSession, options: ReplayOptions): ReplaySummary {
  const agent = new ReplayAgent(session.id);
  let now = time(session.entries[0] ?? { timestamp: new Date().toISOString(), type: "" });
  const dispose = instrumentAgent(agent, {
    agentName: options.agentName ?? "competitor-tracker",
    conversationId: session.id,
    tracer: options.tracer,
    captureMessageContent: true,
    contentMaxBytes: options.contentMaxBytes ?? REPLAY_CONTENT_MAX_BYTES,
    openInference: true,
    clock: () => now,
    logger: { warn: (message: string, error?: unknown) => console.warn(message, error) },
  });

  const sections = new Map<string, string>();
  let legacyPrompt = "";
  const summary: ReplaySummary = { runs: 0, llmCalls: 0, toolCalls: 0 };
  let runMessages: AgentMessage[] | undefined;
  let lastTime = now;
  const pendingTools = new Map<string, { name: string; args: unknown }>();
  const keptIds = new Map<string, number>(); // entry id → index in agent.messages

  const endRun = (): void => {
    if (!runMessages) return;
    now = lastTime;
    for (const [toolCallId, tool] of pendingTools) {
      agent.emit({ type: "tool_execution_end", toolCallId, toolName: tool.name, result: { content: [], details: {} }, isError: true });
    }
    pendingTools.clear();
    agent.emit({ type: "agent_end", messages: runMessages });
    runMessages = undefined;
  };

  const startRun = (at: number): void => {
    endRun();
    now = at;
    agent.emit({ type: "agent_start" });
    runMessages = [];
    summary.runs += 1;
  };

  for (const entry of session.entries) {
    const at = time(entry);

    if (entry.type === "compaction") {
      // Later requests saw the summary plus the kept tail, not the full history.
      const keptFrom = entry.firstKeptEntryId ? keptIds.get(entry.firstKeptEntryId) : undefined;
      const kept = keptFrom === undefined ? [] : agent.messages.slice(keptFrom);
      agent.messages = [
        { role: "user", content: [{ type: "text", text: `[compaction summary]\n${entry.summary ?? ""}` }], timestamp: at } as AgentMessage,
        ...kept,
      ];
      continue;
    }
    if (entry.type !== "message" || !entry.message) continue;
    const message = entry.message as unknown as AgentMessage & Record<string, unknown>;

    if (message.role === "system") {
      const patch = (message.sections ?? {}) as Record<string, string | null>;
      for (const [name, value] of Object.entries(patch)) {
        if (value === null) sections.delete(name);
        else sections.set(name, value);
      }
      if (typeof message.content === "string" && message.content) legacyPrompt = message.content;
      agent.systemPrompt = systemPromptFrom(sections, legacyPrompt);
      continue;
    }

    if (message.role === "user") {
      startRun(at);
      agent.emit({ type: "message_start", message });
      agent.messages = [...agent.messages, message];
      keptIds.set(entry.id ?? "", agent.messages.length - 1);
      agent.emit({ type: "message_end", message });
      runMessages!.push(message);
      lastTime = at;
      continue;
    }

    if (message.role === "assistant") {
      if (!runMessages) startRun(lastTime);
      const assistant = message as unknown as AssistantMessage;
      // Saved when the response finished; the request started after the previous entry.
      const declaredStart = typeof assistant.timestamp === "number" ? assistant.timestamp : Number.NaN;
      now = declaredStart >= lastTime && declaredStart <= at ? declaredStart : lastTime;
      agent.model = { id: assistant.model, provider: assistant.provider } as AgentState["model"];
      agent.emit({ type: "turn_start" });
      agent.emit({ type: "message_start", message: assistant });
      now = at;
      agent.emit({ type: "message_end", message: assistant });
      agent.messages = [...agent.messages, message];
      keptIds.set(entry.id ?? "", agent.messages.length - 1);
      runMessages!.push(message);
      summary.llmCalls += 1;
      for (const block of assistant.content) {
        if (block.type !== "toolCall") continue;
        pendingTools.set(block.id, { name: block.name, args: block.arguments });
        agent.emit({ type: "tool_execution_start", toolCallId: block.id, toolName: block.name, args: block.arguments });
        summary.toolCalls += 1;
      }
      lastTime = at;
      continue;
    }

    if (message.role === "toolResult") {
      const callId = String(message.toolCallId);
      const tool = pendingTools.get(callId);
      now = at;
      if (tool) {
        agent.emit({
          type: "tool_execution_end",
          toolCallId: callId,
          toolName: tool.name,
          result: { content: message.content, details: message.details ?? {} },
          isError: message.isError === true,
        });
        pendingTools.delete(callId);
      }
      agent.messages = [...agent.messages, message];
      keptIds.set(entry.id ?? "", agent.messages.length - 1);
      runMessages?.push(message);
      lastTime = at;
      continue;
    }

    // custom / other roles: part of the context, not a span of their own.
    agent.messages = [...agent.messages, message];
    keptIds.set(entry.id ?? "", agent.messages.length - 1);
    lastTime = at;
  }
  endRun();
  dispose();
  return summary;
}

export function projectSessionDir(cwd: string, home = homedir()): string {
  const encoded = cwd.replace(/^[/\\]/, "").replace(/[/\\:]/g, "-");
  return join(home, ".pi", "agent", "sessions", `--${encoded}--`);
}

export function resolveSessionFiles(args: string[], cwd: string, sessionDir = projectSessionDir(cwd)): string[] {
  const listFiles = (): string[] => {
    try {
      return readdirSync(sessionDir).filter((name) => name.endsWith(".jsonl")).map((name) => join(sessionDir, name));
    } catch {
      throw new Error(`No Pi sessions found in ${sessionDir}`);
    }
  };
  if (args.length === 0 || args.includes("--latest")) {
    const files = listFiles().sort((a, b) => statSync(b).mtimeMs - statSync(a).mtimeMs);
    if (!files[0]) throw new Error(`No Pi sessions found in ${sessionDir}`);
    return [files[0]];
  }
  return args.map((arg) => {
    if (arg.endsWith(".jsonl")) return resolve(cwd, arg);
    const matches = listFiles().filter((file) => file.slice(file.lastIndexOf("_") + 1).startsWith(arg));
    if (matches.length !== 1) {
      throw new Error(matches.length ? `Session id "${arg}" is ambiguous` : `No session matching "${arg}" in ${sessionDir}`);
    }
    return matches[0];
  });
}

async function main(): Promise<void> {
  const args = process.argv.slice(2);
  const files = resolveSessionFiles(args, process.cwd());

  if (!process.env.OTEL_RESOURCE_ATTRIBUTES?.includes("openinference.project.name=")) {
    process.env.OTEL_RESOURCE_ATTRIBUTES = [process.env.OTEL_RESOURCE_ATTRIBUTES, `openinference.project.name=${REPLAY_PROJECT}`]
      .filter(Boolean)
      .join(",");
  }
  applyPhoenixDefaults();
  const tracing = setupTracing();
  try {
    for (const file of files) {
      const session = parseSession(readFileSync(file, "utf8"));
      const result = replaySession(session, { tracer: tracing.tracer });
      console.log(`${file}\n  session ${session.id}: ${result.runs} traces, ${result.llmCalls} LLM calls, ${result.toolCalls} tool calls`);
    }
  } finally {
    await tracing.shutdown();
  }
  const project = /openinference\.project\.name=([^,]+)/.exec(process.env.OTEL_RESOURCE_ATTRIBUTES ?? "")?.[1];
  console.log(`Sent to ${process.env.OTEL_EXPORTER_OTLP_TRACES_ENDPOINT ?? process.env.OTEL_EXPORTER_OTLP_ENDPOINT} (Phoenix project: ${project})`);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch((error) => {
    console.error(error instanceof Error ? error.message : String(error));
    process.exitCode = 1;
  });
}
