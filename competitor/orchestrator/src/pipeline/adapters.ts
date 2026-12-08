import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { isAbsolute, join } from "node:path";
import process from "node:process";
import { createInterface } from "node:readline/promises";

import type { AssistantMessage } from "@earendil-works/pi-ai";
import {
  createAgentSession,
  DefaultResourceLoader,
  getAgentDir,
  ModelRuntime,
  SessionManager,
} from "@earendil-works/pi-coding-agent";
import { trace, type Tracer } from "@opentelemetry/api";

import { instrumentAgent } from "../telemetry/instrument-agent.js";
import { emptyUsage, type ModelRequest, type ModelResult, type ModelRunner, type ReviewIO, type ScanSummary, type ScannerClient } from "./types.js";

// ---------------------------------------------------------------- scanner

export function resolvePython(root: string, configured: string): string {
  const path = isAbsolute(configured) ? configured : join(root, configured);
  return existsSync(path) ? path : "python3";
}

/** Run a Python command. With `json` (default) stdout's last line must be one JSON value. */
export function runPython(python: string, args: string[], cwd: string, options: { json?: boolean } = {}): Promise<unknown> {
  return new Promise((resolve, reject) => {
    // stderr is inherited so scanner progress shows in the terminal; stdout carries one JSON line.
    const child = spawn(python, args, { cwd, stdio: ["ignore", "pipe", "inherit"] });
    let stdout = "";
    child.stdout.setEncoding("utf8");
    child.stdout.on("data", (chunk: string) => { stdout += chunk; });
    child.on("error", reject);
    child.on("close", (code) => {
      if (options.json === false) {
        if (code === 0) return resolve(stdout.trim());
        return reject(new Error(`${args.join(" ")} 失败：退出码 ${code}`));
      }
      const line = stdout.trim().split("\n").at(-1) ?? "";
      let value: unknown;
      try {
        value = line ? JSON.parse(line) : undefined;
      } catch {
        value = undefined;
      }
      if (code === 0 && value !== undefined) return resolve(value);
      const message = (value as { message?: string } | undefined)?.message ?? (stdout.trim() || `退出码 ${code}`);
      reject(new Error(`${args.join(" ")} 失败：${message}`));
    });
  });
}

export class PythonScannerClient implements ScannerClient {
  constructor(private readonly root: string, private readonly python: string) {}

  scan(hours: number, headless: boolean, date?: string): Promise<ScanSummary> {
    const args = ["-m", "competitor_scan_tool.cli", "scan", "--hours", String(hours), "--defer-state"];
    if (date) args.push("--date", date);
    if (headless) args.push("--headless");
    return runPython(this.python, args, this.root) as Promise<ScanSummary>;
  }

  async commitState(runDir: string): Promise<void> {
    await runPython(this.python, ["-m", "competitor_scan_tool.cli", "commit-state", runDir], this.root);
  }

  baseline(hours: number): Promise<Record<string, unknown>> {
    return runPython(this.python, ["-m", "competitor_scan_tool.cli", "baseline", "--hours", String(hours)], this.root) as Promise<
      Record<string, unknown>
    >;
  }
}

// ---------------------------------------------------------------- model

export interface PiModelRunnerOptions {
  root: string;
  tracer?: Tracer;
  contentMaxBytes: number;
  agentDir?: string;
  /** Injected in tests (faux provider); otherwise Pi's configured runtime is used. */
  modelRuntime?: ModelRuntime;
}

/**
 * One fresh Pi session per model call: no tools, no skills, no AGENTS.md, no extensions;
 * the stage's system prompt replaces Pi's own. Spans hang under the stage span.
 */
export class PiModelRunner implements ModelRunner {
  constructor(private readonly options: PiModelRunnerOptions) {}

  async complete(request: ModelRequest): Promise<ModelResult> {
    const { root } = this.options;
    const agentDir = this.options.agentDir ?? getAgentDir();
    const resourceLoader = new DefaultResourceLoader({
      cwd: root,
      agentDir,
      noExtensions: true,
      noSkills: true,
      noPromptTemplates: true,
      noContextFiles: true,
      noThemes: true,
      systemPromptOverride: () => request.system,
      appendSystemPromptOverride: () => [],
    });
    await resourceLoader.reload();

    let modelRuntime = this.options.modelRuntime;
    let model;
    if (request.config.provider && request.config.model) {
      modelRuntime ??= await ModelRuntime.create();
      model = modelRuntime.getModel(request.config.provider, request.config.model);
      if (!model) throw new Error(`Pi 中找不到模型 ${request.config.provider}/${request.config.model}`);
    }

    const { session } = await createAgentSession({
      cwd: root,
      agentDir,
      resourceLoader,
      sessionManager: SessionManager.inMemory(root),
      ...(modelRuntime ? { modelRuntime } : {}),
      ...(model ? { model } : {}),
      thinkingLevel: request.config.thinking,
      noTools: "all",
    });
    const dispose = instrumentAgent(session.agent, {
      agentName: `competitor-tracker.${request.stage}`,
      conversationId: request.runId,
      tracer: this.options.tracer ?? trace.getTracer("competitor-tracker-pipeline"),
      captureMessageContent: true,
      contentMaxBytes: this.options.contentMaxBytes,
      parentContext: request.parentContext,
      attributes: { "app.stage": request.stage, "app.run_id": request.runId },
      logger: { warn: () => undefined },
    });
    try {
      await session.prompt(request.user);
    } finally {
      dispose();
    }
    const assistants = session.messages.filter((message): message is AssistantMessage => message.role === "assistant");
    session.dispose();
    const last = assistants.at(-1);
    if (!last) throw new Error(`${request.stage}：模型没有返回内容`);
    if (last.stopReason === "error" || last.stopReason === "aborted") {
      throw new Error(`${request.stage}：模型调用失败：${last.errorMessage ?? last.stopReason}`);
    }
    const usage = emptyUsage();
    for (const message of assistants) {
      usage.input_tokens += message.usage.input + message.usage.cacheRead + message.usage.cacheWrite;
      usage.output_tokens += message.usage.output;
      usage.reasoning_tokens += message.usage.reasoning ?? 0;
      usage.cache_read_tokens += message.usage.cacheRead;
      usage.cost += message.usage.cost.total;
      usage.model_calls += 1;
    }
    const text = last.content
      .filter((block): block is { type: "text"; text: string } => block.type === "text")
      .map((block) => block.text)
      .join("");
    return { text, usage, model: `${last.provider}/${last.model}` };
  }
}

// ---------------------------------------------------------------- terminal

export function terminalIO(): ReviewIO & { close(): void } {
  const rl = createInterface({ input: process.stdin, output: process.stdout });
  return {
    print: (text) => console.log(text),
    ask: (question) => rl.question(question),
    close: () => rl.close(),
  };
}
