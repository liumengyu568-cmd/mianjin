/**
 * OpenInference compatibility layer for Arize Phoenix.
 *
 * Phoenix OSS renders spans from OpenInference attributes (openinference.span.kind,
 * llm.*, tool.*, input.value, ...). The primary instrumentation writes OTel GenAI
 * `gen_ai.*` attributes; this module derives the OpenInference aliases from the same
 * Pi data so both conventions stay in sync. Disable with OTEL_OPENINFERENCE_COMPAT=false.
 */
import type { AgentMessage } from "@earendil-works/pi-agent-core";
import type { AssistantMessage, Usage } from "@earendil-works/pi-ai";
import type { Attributes, AttributeValue } from "@opentelemetry/api";

import { truncateText } from "./content.js";

export const OI = {
  spanKind: "openinference.span.kind",
  inputValue: "input.value",
  inputMimeType: "input.mime_type",
  outputValue: "output.value",
  outputMimeType: "output.mime_type",
  sessionId: "session.id",
  agentName: "agent.name",
  modelName: "llm.model_name",
  provider: "llm.provider",
  invocationParameters: "llm.invocation_parameters",
  inputMessages: "llm.input_messages",
  outputMessages: "llm.output_messages",
  tokenPrompt: "llm.token_count.prompt",
  tokenCompletion: "llm.token_count.completion",
  tokenTotal: "llm.token_count.total",
  tokenCacheRead: "llm.token_count.prompt_details.cache_read",
  tokenCacheWrite: "llm.token_count.prompt_details.cache_write",
  tokenReasoning: "llm.token_count.completion_details.reasoning",
  costPrompt: "llm.cost.prompt",
  costCompletion: "llm.cost.completion",
  costTotal: "llm.cost.total",
  toolName: "tool.name",
  toolId: "tool.id",
} as const;

export type OpenInferenceSpanKind = "AGENT" | "LLM" | "TOOL";

/** Default budget for flattened llm.input_messages.* attributes (OTel default span limit is 128). */
export const DEFAULT_INPUT_MESSAGE_ATTRIBUTE_BUDGET = 64;

export function parseOpenInferenceCompat(value = process.env.OTEL_OPENINFERENCE_COMPAT): boolean {
  return value?.toLowerCase() !== "false";
}

const PROVIDERS: Record<string, string> = {
  "amazon-bedrock": "aws",
  azure: "azure",
  "azure-openai-responses": "azure",
  google: "google",
  "google-vertex": "google",
  "google-gemini-cli": "google",
  mistral: "mistralai",
  xai: "xai",
};

export function openInferenceProvider(provider: string): string {
  return PROVIDERS[provider] ?? provider;
}

export function spanKindAttributes(kind: OpenInferenceSpanKind, sessionId?: string): Attributes {
  const attributes: Attributes = { [OI.spanKind]: kind };
  if (sessionId) attributes[OI.sessionId] = sessionId;
  return attributes;
}

export function llmRequestAttributes(model: {
  id: string;
  provider: string;
  maxTokens?: number;
  temperature?: number;
}): Attributes {
  const parameters: Record<string, number> = {};
  if (typeof model.maxTokens === "number") parameters.max_tokens = model.maxTokens;
  if (typeof model.temperature === "number") parameters.temperature = model.temperature;
  return {
    [OI.modelName]: model.id,
    [OI.provider]: openInferenceProvider(model.provider),
    [OI.invocationParameters]: JSON.stringify(parameters),
  };
}

export function llmUsageAttributes(usage: Usage): Attributes {
  const prompt = usage.input + usage.cacheRead + usage.cacheWrite;
  const attributes: Attributes = {
    [OI.tokenPrompt]: prompt,
    [OI.tokenCompletion]: usage.output,
    [OI.tokenTotal]: prompt + usage.output,
    [OI.costPrompt]: usage.cost.input + usage.cost.cacheRead + usage.cost.cacheWrite,
    [OI.costCompletion]: usage.cost.output,
    [OI.costTotal]: usage.cost.total,
  };
  if (usage.cacheRead > 0) attributes[OI.tokenCacheRead] = usage.cacheRead;
  if (usage.cacheWrite > 0) attributes[OI.tokenCacheWrite] = usage.cacheWrite;
  if (usage.reasoning !== undefined) attributes[OI.tokenReasoning] = usage.reasoning;
  return attributes;
}

/** Joins the text blocks of a Pi message content value. Thinking and images are skipped. */
export function textOf(content: unknown): string {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content
    .filter((block): block is { type: "text"; text: string } =>
      typeof block === "object" && block !== null &&
      (block as { type?: unknown }).type === "text" && typeof (block as { text?: unknown }).text === "string")
    .map((block) => block.text)
    .join("\n");
}

type Flat = Array<[string, AttributeValue]>;

function flattenMessage(message: AgentMessage | { role: "system"; content: string }, maxBytes: number): Flat | undefined {
  const flat: Flat = [];
  const text = (value: string): string => truncateText(value, maxBytes).value;

  if (message.role === "system") {
    flat.push(["message.role", "system"], ["message.content", text(textOf(message.content))]);
  } else if (message.role === "user") {
    flat.push(["message.role", "user"], ["message.content", text(textOf(message.content))]);
  } else if (message.role === "toolResult") {
    flat.push(
      ["message.role", "tool"],
      ["message.tool_call_id", message.toolCallId],
      ["message.content", text(textOf(message.content))],
    );
  } else if (message.role === "assistant") {
    flat.push(["message.role", "assistant"]);
    const body = textOf(message.content);
    if (body) flat.push(["message.content", text(body)]);
    let index = 0;
    for (const block of message.content) {
      if (block.type !== "toolCall") continue;
      const prefix = `message.tool_calls.${index}.tool_call`;
      flat.push(
        [`${prefix}.id`, block.id],
        [`${prefix}.function.name`, block.name],
        [`${prefix}.function.arguments`, text(JSON.stringify(block.arguments ?? {}))],
      );
      index += 1;
    }
  } else {
    return undefined;
  }
  return flat;
}

/**
 * Flattens the conversation into llm.input_messages.{i}.* attributes. Keeps the system
 * prompt plus the most recent messages that fit the attribute budget, so long agent runs
 * never exceed the SDK span attribute limit and silently drop data.
 */
export function inputMessageAttributes(
  systemPrompt: string,
  messages: AgentMessage[],
  maxBytes: number,
  budget = DEFAULT_INPUT_MESSAGE_ATTRIBUTE_BUDGET,
): Attributes {
  const system = systemPrompt ? flattenMessage({ role: "system", content: systemPrompt }, maxBytes) : undefined;
  let remaining = budget - (system?.length ?? 0);
  const kept: Flat[] = [];
  let dropped = 0;
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const flat = flattenMessage(messages[index], maxBytes);
    if (!flat) continue;
    if (flat.length > remaining) {
      dropped = index + 1;
      break;
    }
    remaining -= flat.length;
    kept.unshift(flat);
  }

  const ordered = system && system.length <= budget ? [system, ...kept] : kept;
  const attributes: Attributes = {};
  ordered.forEach((flat, index) => {
    for (const [key, value] of flat) attributes[`${OI.inputMessages}.${index}.${key}`] = value;
  });
  if (dropped > 0) attributes["app.openinference.input_messages.dropped"] = dropped;
  return attributes;
}

export function outputMessageAttributes(message: AssistantMessage, maxBytes: number): Attributes {
  const attributes: Attributes = {};
  for (const [key, value] of flattenMessage(message, maxBytes) ?? []) {
    attributes[`${OI.outputMessages}.0.${key}`] = value;
  }
  return attributes;
}

export function valueAttributes(direction: "input" | "output", value: unknown, maxBytes: number): Attributes {
  const isText = typeof value === "string";
  const serialized = isText ? value : JSON.stringify(value ?? null);
  return {
    [direction === "input" ? OI.inputValue : OI.outputValue]: truncateText(serialized, maxBytes).value,
    [direction === "input" ? OI.inputMimeType : OI.outputMimeType]: isText ? "text/plain" : "application/json",
  };
}
