import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";

import type { PipelineConfig } from "./types.js";

export const CONFIG_FILE = "pipeline.config.json";

export const DEFAULT_CONFIG: PipelineConfig = {
  windowHours: 24,
  coverage: { warnBelow: 0.95, blockBelow: 0.85 },
  maxSelectedEvents: 8,
  // AGENTS.md: 财报、并购、融资、IPO 等重要信息不得静默删除，所以标题命中时一律进入精判。
  forceExamine: ["earnings", "财报", "shareholder", "IPO", "acqui", "收购", "并购", "raises \\$", "融资", "funding"],
  models: {
    triage: { thinking: "low" },
    judge: { thinking: "high" },
    write: { thinking: "high" },
  },
  writerContentMaxChars: 12_000,
  writer: { maxAttempts: 3, minOutputTokens: 500 },
  traceContentMaxBytes: 65_536,
  scanner: { python: "scanner/.venv/bin/python", headless: false },
};

type DeepPartial<T> = { [K in keyof T]?: T[K] extends object ? (T[K] extends unknown[] ? T[K] : DeepPartial<T[K]>) : T[K] };

function merge<T>(base: T, override: DeepPartial<T> | undefined): T {
  if (!override) return base;
  const result: Record<string, unknown> = { ...(base as Record<string, unknown>) };
  for (const [key, value] of Object.entries(override)) {
    const current = result[key];
    result[key] = value && typeof value === "object" && !Array.isArray(value) && current && typeof current === "object"
      ? merge(current, value as DeepPartial<typeof current>)
      : value;
  }
  return result as T;
}

export function loadConfig(root: string): PipelineConfig {
  const path = join(root, CONFIG_FILE);
  if (!existsSync(path)) return DEFAULT_CONFIG;
  return merge(DEFAULT_CONFIG, JSON.parse(readFileSync(path, "utf8")) as DeepPartial<PipelineConfig>);
}

/** Project files whose content defines a stage's behaviour; their hashes go into the manifest. */
export const VERSIONED_FILES = {
  classifier_skill: ".agents/skills/competitor-classifier/SKILL.md",
  selection_rules: ".agents/skills/competitor-classifier/references/selection-rules.md",
  classifier_examples: ".agents/skills/competitor-classifier/references/examples.md",
  prepare_script: ".agents/skills/competitor-classifier/scripts/prepare_candidates.py",
  writing_skill: ".agents/skills/office-competitor-writing/SKILL.md",
  style_guide: ".agents/skills/office-competitor-writing/references/style-guide.md",
  editorial_profile: ".agents/skills/office-competitor-writing/references/editorial-profile.md",
  source_policy: ".agents/skills/office-competitor-writing/references/source-policy.md",
  technical_accuracy: ".agents/skills/office-competitor-writing/references/technical-accuracy.md",
  pipeline_prompts: "orchestrator/src/pipeline/prompts.ts",
  pipeline_config: CONFIG_FILE,
} as const;

export function hashFile(path: string): string {
  if (!existsSync(path)) return "missing";
  return `sha256:${createHash("sha256").update(readFileSync(path)).digest("hex").slice(0, 12)}`;
}

export function fileVersions(root: string): Record<string, string> {
  return Object.fromEntries(Object.entries(VERSIONED_FILES).map(([name, path]) => [name, hashFile(join(root, path))]));
}
