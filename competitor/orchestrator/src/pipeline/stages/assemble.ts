import { CATEGORIES, extractJson } from "../prompts.js";
import {
  DECISIONS,
  DYNAMIC_TYPES,
  type CandidatesDocument,
  type DecisionRecord,
  type DecisionsDocument,
  type Judgment,
} from "../types.js";
import type { TriageResult } from "./triage.js";

export interface AssembleInput {
  runId: string;
  classifierVersion: string;
  candidates: CandidatesDocument;
  triage: TriageResult;
  judgments: Judgment[];
  maxSelectedEvents: number;
}

export interface AssembleResult {
  /** Problems the model must fix (sent back to the judge once). */
  errors: string[];
  /** Fixed automatically or only worth flagging. */
  warnings: string[];
  document?: DecisionsDocument;
}

export function parseJudgments(text: string): Judgment[] {
  const raw = extractJson<unknown>(text);
  const list = Array.isArray(raw) ? raw : (raw as { decisions?: unknown })?.decisions;
  if (!Array.isArray(list)) throw new Error("精判输出不是 JSON 数组");
  return list.filter((item): item is Judgment => typeof item === "object" && item !== null);
}

const usable = (status: string, excerpt: string) => (status === "success" || status === "partial") && excerpt.length > 0;

export function assembleDecisions(input: AssembleInput): AssembleResult {
  const errors: string[] = [];
  const warnings: string[] = [];
  const byId = new Map(input.candidates.candidates.map((candidate) => [candidate.candidate_id, candidate]));
  const examined = new Set(input.triage.examine);
  const judged = new Map<string, Judgment>();

  for (const raw of input.judgments) {
    const id = String(raw.candidate_id ?? "");
    if (!examined.has(id)) {
      errors.push(`${id || "（缺少 candidate_id）"}：不在本次精判清单中`);
      continue;
    }
    if (judged.has(id)) {
      errors.push(`${id}：重复输出`);
      continue;
    }
    const judgment: Judgment = { ...raw, candidate_id: id };
    if (!DECISIONS.includes(judgment.decision)) {
      errors.push(`${id}：decision 必须是 ${DECISIONS.join(" / ")}，实际为 ${JSON.stringify(judgment.decision)}`);
      continue;
    }
    if (judgment.decision !== "dropped") {
      const missing = (["category", "dynamic_type", "cn_title", "event_key"] as const).filter((field) => !judgment[field]);
      if (missing.length) errors.push(`${id}：${judgment.decision} 缺少字段 ${missing.join("、")}`);
      if (judgment.dynamic_type && !(DYNAMIC_TYPES as readonly string[]).includes(judgment.dynamic_type)) {
        errors.push(`${id}：dynamic_type 必须是 ${DYNAMIC_TYPES.join(" / ")}`);
      }
      if (judgment.category && !(CATEGORIES as readonly string[]).includes(judgment.category)) {
        warnings.push(`${id}：赛道“${judgment.category}”不在常用列表中`);
      }
      const candidate = byId.get(id)!;
      if (judgment.decision === "selected" && !usable(candidate.content_status, candidate.body_excerpt)) {
        judgment.decision = "pending";
        judgment.reason = `${judgment.reason ?? ""}（正文不可用，自动改为待核验）`.trim();
        warnings.push(`${id}：正文不可用，selected 已改为 pending`);
      }
    }
    judged.set(id, judgment);
  }
  for (const id of examined) {
    if (!judged.has(id)) errors.push(`${id}：缺少判断结果`);
  }
  if (errors.length) return { errors, warnings };

  const records: DecisionRecord[] = [];
  for (const dropped of input.candidates.hard_dropped) {
    records.push({
      candidate_id: dropped.candidate_id,
      url: dropped.url,
      title: dropped.title,
      source: "",
      decision: "dropped",
      reason_code: dropped.reason_code,
      reason: "脚本硬过滤",
      stage: "hard_filter",
    });
  }
  for (const candidate of input.candidates.candidates) {
    const base = { url: candidate.url, title: candidate.title, source: candidate.source };
    const judgment = judged.get(candidate.candidate_id);
    if (judgment) {
      records.push({ ...judgment, ...base, stage: "judge" });
      continue;
    }
    const drop = input.triage.drop.find((entry) => entry.id === candidate.candidate_id);
    records.push({
      candidate_id: candidate.candidate_id,
      ...base,
      decision: "dropped",
      reason_code: drop?.reason_code ?? "OFF",
      reason: "标题初筛淘汰",
      stage: "triage",
    });
  }

  const selected = records.filter((record) => record.decision === "selected");
  const events = new Set(selected.map((record) => record.event_key));
  if (events.size > input.maxSelectedEvents) {
    warnings.push(`入选事件 ${events.size} 个，超过上限 ${input.maxSelectedEvents} 个，请在人工确认时重点筛减`);
  }
  const count = (decision: string) => records.filter((record) => record.decision === decision).length;
  return {
    errors,
    warnings,
    document: {
      scan_id: input.candidates.scan_id,
      run_id: input.runId,
      classifier_version: input.classifierVersion,
      summary: {
        candidates: input.candidates.candidates.length + input.candidates.hard_dropped.length,
        hard_dropped: input.candidates.hard_dropped.length,
        triage_dropped: input.triage.drop.length,
        judged: judged.size,
        selected: selected.length,
        pending: count("pending"),
        dropped: count("dropped"),
        selected_events: events.size,
      },
      warnings,
      decisions: records,
    },
  };
}
