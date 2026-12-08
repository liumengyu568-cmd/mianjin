import type { ThinkingLevel } from "@earendil-works/pi-agent-core";
import type { Context } from "@opentelemetry/api";

/** Pipeline stages in execution order. */
export const STAGES = ["scan", "prepare", "triage", "judge", "assemble", "review", "write", "check", "finalize"] as const;
export type StageName = (typeof STAGES)[number];

export type StageStatus = "pending" | "running" | "done" | "failed" | "blocked";

export interface StageUsage {
  input_tokens: number;
  output_tokens: number;
  reasoning_tokens: number;
  cache_read_tokens: number;
  cost: number;
  model_calls: number;
}

export interface StageRecord {
  status: StageStatus;
  started_at?: string;
  finished_at?: string;
  seconds?: number;
  usage?: StageUsage;
  trace_id?: string;
  versions?: Record<string, string>;
  notes?: string[];
  error?: string;
}

export interface Manifest {
  run_id: string;
  date: string;
  /** Present for a scan of a given date; that day is also `date`. */
  target_date?: string;
  window_hours: number;
  scan_id: string;
  created_at: string;
  versions: Record<string, string>;
  models: Record<string, ModelStageConfig>;
  trace: { session_id: string; phoenix_project: string };
  stages: Partial<Record<StageName, StageRecord>>;
  warnings: string[];
}

export interface ModelStageConfig {
  /** Pi provider id; omit to use Pi's configured default model. */
  provider?: string;
  /** Pi model id; omit to use Pi's configured default model. */
  model?: string;
  thinking: ThinkingLevel;
}

export interface PipelineConfig {
  windowHours: number;
  coverage: { warnBelow: number; blockBelow: number };
  maxSelectedEvents: number;
  /** Candidate titles matching any of these (case-insensitive) always go to the judge stage. */
  forceExamine: string[];
  models: { triage: ModelStageConfig; judge: ModelStageConfig; write: ModelStageConfig };
  /** Per-source character cap for page text sent to the writer. */
  writerContentMaxChars: number;
  /** Write-stage guard: regenerate when the draft is not a usable report. */
  writer: { maxAttempts: number; minOutputTokens: number };
  /** Byte cap for captured prompt/response content on spans. */
  traceContentMaxBytes: number;
  scanner: { python: string; headless: boolean };
}

/** Candidate as produced by prepare_candidates.py. */
export interface Candidate {
  candidate_id: string;
  source_id: string;
  source: string;
  source_type: string;
  title: string;
  url: string;
  published_at?: string | null;
  time_evidence?: string;
  content_status: string;
  body_excerpt: string;
  content_error?: string | null;
}

export interface CandidatesDocument {
  schema_version: number;
  scan_id: string;
  summary: Record<string, number>;
  hard_dropped: Array<{ candidate_id: string; url: string; title: string; reason_code: string }>;
  candidates: Candidate[];
}

export const DECISIONS = ["selected", "pending", "dropped"] as const;
export type Decision = (typeof DECISIONS)[number];
export const DYNAMIC_TYPES = ["功能更新", "新闻动态", "行业动态", "专家访谈"] as const;

export interface Judgment {
  candidate_id: string;
  decision: Decision;
  category?: string;
  dynamic_type?: string;
  cn_title?: string;
  event_key?: string;
  reason_code?: string;
  reason?: string;
}

export interface DecisionRecord extends Judgment {
  url: string;
  title: string;
  source: string;
  stage: "hard_filter" | "triage" | "judge";
}

export interface DecisionsDocument {
  scan_id: string;
  run_id: string;
  classifier_version: string;
  summary: {
    candidates: number;
    hard_dropped: number;
    triage_dropped: number;
    judged: number;
    selected: number;
    pending: number;
    dropped: number;
    selected_events: number;
  };
  warnings: string[];
  decisions: DecisionRecord[];
}

export interface ReviewEvent {
  event_key: string;
  candidate_ids: string[];
  agent: "selected" | "pending" | "dropped";
  human: "keep" | "drop" | "add" | "skip";
  reason?: string;
}

export interface ReviewDocument {
  run_id: string;
  reviewed_at: string;
  events: ReviewEvent[];
  missed_check: "full" | "sampled" | "none";
}

export interface ModelRequest {
  stage: StageName;
  system: string;
  user: string;
  config: ModelStageConfig;
  runId: string;
  /** Stage span context; the model call's spans become its children. */
  parentContext?: Context;
}

export interface ModelResult {
  text: string;
  usage: StageUsage;
  model: string;
}

export interface ModelRunner {
  complete(request: ModelRequest): Promise<ModelResult>;
}

export interface ScanSummary {
  scan_id: string;
  generated_at: string;
  window_hours: number;
  summary: { source_count: number; unconfirmed_source_count: number; [key: string]: number };
  unconfirmed_sources: Array<{ source_id: string; source_name?: string; error?: string | null }>;
  output_path: string;
  run_dir: string;
  elapsed_seconds: number;
  state_next_path?: string;
  /** Set when one past calendar day was scanned (Beijing time) instead of the last N hours. */
  target_date?: string;
  window_start?: string;
  window_end?: string;
}

export interface ScannerClient {
  /** `date` (YYYY-MM-DD) scans that calendar day instead of the last `hours`. */
  scan(hours: number, headless: boolean, date?: string): Promise<ScanSummary>;
  commitState(runDir: string): Promise<void>;
  baseline(hours: number): Promise<Record<string, unknown>>;
}

export interface ReviewIO {
  print(text: string): void;
  ask(question: string): Promise<string>;
}

export const emptyUsage = (): StageUsage => ({
  input_tokens: 0,
  output_tokens: 0,
  reasoning_tokens: 0,
  cache_read_tokens: 0,
  cost: 0,
  model_calls: 0,
});

export function addUsage(a: StageUsage, b: StageUsage): StageUsage {
  return {
    input_tokens: a.input_tokens + b.input_tokens,
    output_tokens: a.output_tokens + b.output_tokens,
    reasoning_tokens: a.reasoning_tokens + b.reasoning_tokens,
    cache_read_tokens: a.cache_read_tokens + b.cache_read_tokens,
    cost: a.cost + b.cost,
    model_calls: a.model_calls + b.model_calls,
  };
}
