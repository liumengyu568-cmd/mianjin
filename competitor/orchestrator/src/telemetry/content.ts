export const DEFAULT_CONTENT_MAX_BYTES = 8192;

export interface EncodedContent {
  value: string;
  truncated: boolean;
}

export function parseContentCapture(value = process.env.OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT): boolean {
  return value?.toLowerCase() === "true";
}

export function parseContentMaxBytes(
  value = process.env.OTEL_INSTRUMENTATION_GENAI_CONTENT_MAX_BYTES,
): number {
  const parsed = Number.parseInt(value ?? "", 10);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : DEFAULT_CONTENT_MAX_BYTES;
}

export function encodeContent(value: unknown, maxBytes: number): EncodedContent {
  return truncateText(JSON.stringify(value), maxBytes);
}

export function truncateText(serialized: string, maxBytes: number): EncodedContent {
  const bytes = Buffer.from(serialized, "utf8");
  if (bytes.length <= maxBytes) return { value: serialized, truncated: false };

  const suffix = "…";
  const suffixBytes = Buffer.byteLength(suffix, "utf8");
  const limit = Math.max(0, maxBytes - suffixBytes);
  let end = Math.min(serialized.length, limit);
  while (end > 0 && Buffer.byteLength(serialized.slice(0, end), "utf8") > limit) end -= 1;
  return { value: `${serialized.slice(0, end)}${suffix}`, truncated: true };
}
import type { AgentMessage } from "@earendil-works/pi-agent-core";
import type { AssistantMessage } from "@earendil-works/pi-ai";


function contentParts(content: unknown): unknown[] {
  const blocks = typeof content === "string" ? [{ type: "text", text: content }] : content;
  if (!Array.isArray(blocks)) return [];
  const parts: unknown[] = [];
  for (const block of blocks) {
    if (typeof block !== "object" || block === null) continue;
    const value = block as Record<string, unknown>;
    if (value.type === "text" && typeof value.text === "string") {
      parts.push({ type: "text", content: value.text });
    } else if (value.type === "thinking" && typeof value.thinking === "string") {
      parts.push({ type: "reasoning", content: value.thinking });
    } else if (value.type === "toolCall") {
      parts.push({
        type: "tool_call",
        id: value.id,
        name: value.name,
        arguments: value.arguments,
      });
    } else if (value.type === "image") {
      parts.push({ type: "image", mime_type: value.mimeType });
    }
  }
  return parts;
}

export function systemInstructions(systemPrompt: string): unknown[] {
  return [{ type: "text", content: systemPrompt }];
}

export function inputMessages(messages: AgentMessage[]): unknown[] {
  const result: unknown[] = [];
  for (const message of messages) {
    if (message.role === "system") continue;
    if (message.role === "toolResult") {
      result.push({
        role: "tool",
        parts: [{
          type: "tool_call_response",
          id: message.toolCallId,
          result: contentParts(message.content),
        }],
      });
    } else if (message.role === "user" || message.role === "assistant") {
      result.push({ role: message.role, parts: contentParts(message.content) });
    }
  }
  return result;
}

export function outputMessages(message: AssistantMessage): unknown[] {
  return [{
    role: "assistant",
    parts: contentParts(message.content),
    finish_reason: message.stopReason,
  }];
}
