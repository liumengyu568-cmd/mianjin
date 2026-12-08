import { addUsage, emptyUsage, STAGES, type DecisionsDocument, type Manifest, type ReviewDocument, type StageUsage } from "../types.js";
import type { ChecksDocument } from "./check.js";
import type { CoverageReport } from "./coverage.js";

export interface RunMetrics {
  run_id: string;
  versions: Record<string, string>;
  coverage: number | null;
  candidates: number;
  selected_events: number;
  pending_events: number;
  review: {
    kept: number;
    dropped: number;
    added: number;
    missed_check: ReviewDocument["missed_check"];
    /** kept / (kept + dropped) among agent-selected events. */
    precision: number | null;
    /** kept / (kept + added); null when the dropped list was not looked at. */
    recall: number | null;
  } | null;
  checks_passed: number | null;
  /** Share of draft lines that changed in final.md (0 = untouched). */
  edit_ratio: number | null;
  seconds: Partial<Record<string, number>>;
  usage: Partial<Record<string, StageUsage>> & { total: StageUsage };
}

function lcsLength(a: string[], b: string[]): number {
  const row = new Array<number>(b.length + 1).fill(0);
  for (const line of a) {
    let previous = 0;
    for (let j = 1; j <= b.length; j += 1) {
      const saved = row[j];
      row[j] = line === b[j - 1] ? previous + 1 : Math.max(row[j], row[j - 1]);
      previous = saved;
    }
  }
  return row[b.length];
}

export function editRatio(draft: string, final: string): number {
  const a = draft.split("\n").map((line) => line.trim()).filter(Boolean);
  const b = final.split("\n").map((line) => line.trim()).filter(Boolean);
  if (!a.length && !b.length) return 0;
  return Math.round((1 - lcsLength(a, b) / Math.max(a.length, b.length)) * 1000) / 1000;
}

const ratio = (part: number, whole: number) => (whole > 0 ? Math.round((part / whole) * 1000) / 1000 : null);

export function computeMetrics(input: {
  manifest: Manifest;
  coverage?: CoverageReport;
  decisions?: DecisionsDocument;
  review?: ReviewDocument;
  checks?: ChecksDocument;
  draft?: string;
  final?: string;
}): RunMetrics {
  const { manifest, review } = input;
  const agentSelected = review?.events.filter((event) => event.agent === "selected") ?? [];
  const kept = agentSelected.filter((event) => event.human === "keep").length;
  const dropped = agentSelected.filter((event) => event.human === "drop").length;
  const added = review?.events.filter((event) => event.human === "add").length ?? 0;

  let total = emptyUsage();
  const usage: Partial<Record<string, StageUsage>> = {};
  const seconds: Partial<Record<string, number>> = {};
  for (const stage of STAGES) {
    const record = manifest.stages[stage];
    if (record?.seconds !== undefined) seconds[stage] = record.seconds;
    if (record?.usage) {
      usage[stage] = record.usage;
      total = addUsage(total, record.usage);
    }
  }

  return {
    run_id: manifest.run_id,
    versions: manifest.versions,
    coverage: input.coverage?.coverage ?? null,
    candidates: input.decisions?.summary.candidates ?? 0,
    selected_events: input.decisions?.summary.selected_events ?? 0,
    pending_events: new Set(input.decisions?.decisions.filter((record) => record.decision === "pending").map((record) => record.event_key)).size,
    review: review
      ? {
          kept,
          dropped,
          added,
          missed_check: review.missed_check,
          precision: ratio(kept, kept + dropped),
          recall: review.missed_check === "none" ? null : ratio(kept, kept + added),
        }
      : null,
    checks_passed: input.checks ? ratio(input.checks.items.filter((item) => item.passed).length, input.checks.items.length) : null,
    edit_ratio: input.draft !== undefined && input.final !== undefined ? editRatio(input.draft, input.final) : null,
    seconds,
    usage: { ...usage, total },
  };
}
