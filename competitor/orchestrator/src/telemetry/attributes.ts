import type { AssistantMessage, Usage } from "@earendil-works/pi-ai";
import type { Attributes } from "@opentelemetry/api";

const PROVIDER_NAMES: Record<string, string> = {
  "amazon-bedrock": "aws.bedrock",
  azure: "azure.ai.openai",
  google: "gcp.gen_ai",
  "google-vertex": "gcp.vertex_ai",
  xai: "x_ai",
};

export function normalizeProvider(provider: string): string {
  return PROVIDER_NAMES[provider] ?? provider;
}

export function normalizeFinishReason(reason: AssistantMessage["stopReason"]): string {
  if (reason === "toolUse") return "tool_calls";
  return reason;
}

export function usageAttributes(usage: Usage): Attributes {
  const attributes: Attributes = {
    "gen_ai.usage.input_tokens": usage.input + usage.cacheRead + usage.cacheWrite,
    "gen_ai.usage.output_tokens": usage.output,
    "app.gen_ai.cost.input": usage.cost.input,
    "app.gen_ai.cost.output": usage.cost.output,
    "app.gen_ai.cost.cache_read": usage.cost.cacheRead,
    "app.gen_ai.cost.cache_write": usage.cost.cacheWrite,
    "app.gen_ai.cost.total": usage.cost.total,
  };

  if (usage.cacheRead > 0) {
    attributes["gen_ai.usage.cache_read.input_tokens"] = usage.cacheRead;
  }
  if (usage.cacheWrite > 0) {
    attributes["gen_ai.usage.cache_creation.input_tokens"] = usage.cacheWrite;
  }
  if (usage.cacheWrite1h !== undefined) {
    attributes["app.gen_ai.usage.cache_creation_1h.input_tokens"] = usage.cacheWrite1h;
  }
  if (usage.reasoning !== undefined) {
    attributes["gen_ai.usage.reasoning.output_tokens"] = usage.reasoning;
  }
  if (usage.cost.totalFromProvider !== undefined) {
    attributes["app.gen_ai.cost.total_from_provider"] = usage.cost.totalFromProvider;
  }
  return attributes;
}
