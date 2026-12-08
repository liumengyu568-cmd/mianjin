import { extractJson, TRIAGE_DROP_CODES } from "../prompts.js";
import type { Candidate } from "../types.js";

export interface TriageResult {
  examine: string[];
  drop: Array<{ id: string; reason_code: string }>;
  /** Ids the model dropped but a forceExamine pattern sent to the judge anyway. */
  forced: string[];
  /** Ids the model did not mention; examined by default. */
  missing: string[];
  /** Ids the model invented; ignored. */
  unknown: string[];
}

interface RawTriage {
  examine?: unknown;
  drop?: unknown;
}

export function parseTriage(text: string, candidates: Candidate[], forceExamine: string[]): TriageResult {
  const raw = extractJson<RawTriage>(text);
  const known = new Map(candidates.map((candidate) => [candidate.candidate_id, candidate]));
  const patterns = forceExamine.map((pattern) => new RegExp(pattern, "i"));
  const examine = new Set<string>();
  const drop = new Map<string, string>();
  const unknown: string[] = [];

  for (const id of Array.isArray(raw.examine) ? raw.examine : []) {
    if (typeof id !== "string") continue;
    if (known.has(id)) examine.add(id);
    else unknown.push(id);
  }
  for (const entry of Array.isArray(raw.drop) ? raw.drop : []) {
    const id = typeof entry === "string" ? entry : (entry as { id?: unknown })?.id;
    if (typeof id !== "string") continue;
    if (!known.has(id)) {
      unknown.push(id);
      continue;
    }
    if (examine.has(id)) continue; // listed in both: examining is the safe side
    const code = String((entry as { reason_code?: unknown })?.reason_code ?? "OFF").toUpperCase();
    drop.set(id, (TRIAGE_DROP_CODES as readonly string[]).includes(code) ? code : "OFF");
  }

  const forced: string[] = [];
  for (const id of [...drop.keys()]) {
    if (patterns.some((pattern) => pattern.test(known.get(id)!.title))) {
      drop.delete(id);
      examine.add(id);
      forced.push(id);
    }
  }
  const missing = candidates.map((candidate) => candidate.candidate_id).filter((id) => !examine.has(id) && !drop.has(id));
  for (const id of missing) examine.add(id);

  const order = new Map(candidates.map((candidate, index) => [candidate.candidate_id, index]));
  const byOrder = (a: string, b: string) => order.get(a)! - order.get(b)!;
  return {
    examine: [...examine].sort(byOrder),
    drop: [...drop.entries()].sort(([a], [b]) => byOrder(a, b)).map(([id, reason_code]) => ({ id, reason_code })),
    forced,
    missing,
    unknown,
  };
}
