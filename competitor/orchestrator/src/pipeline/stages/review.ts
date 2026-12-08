import type { DecisionRecord, DecisionsDocument, ReviewDocument, ReviewEvent, ReviewIO } from "../types.js";

export interface EventGroup {
  event_key: string;
  decision: "selected" | "pending";
  records: DecisionRecord[];
}

export function groupEvents(decisions: DecisionsDocument): EventGroup[] {
  const groups = new Map<string, EventGroup>();
  for (const record of decisions.decisions) {
    if (record.decision === "dropped") continue;
    const key = record.event_key || record.candidate_id;
    const group = groups.get(key) ?? { event_key: key, decision: record.decision, records: [] };
    if (record.decision === "selected") group.decision = "selected";
    group.records.push(record);
    groups.set(key, group);
  }
  return [...groups.values()].sort((a, b) => (a.decision === b.decision ? 0 : a.decision === "selected" ? -1 : 1));
}

function describe(group: EventGroup, index: number): string {
  const head = group.records.find((record) => record.decision === group.decision) ?? group.records[0];
  const sources = group.records.map((record) => `${record.candidate_id} ${record.source}：${record.title}`);
  return [
    `[${index}] ${head.cn_title ?? head.title}`,
    `    ${head.category ?? "未分类"} ·【${head.dynamic_type ?? "未定"}】· ${group.event_key}`,
    ...sources.map((line) => `    - ${line}`),
    `    理由：${head.reason ?? ""}`,
  ].join("\n");
}

/** Split "n 常规功能更新" into the verdict word and an optional reason. */
function parseAnswer(answer: string): { word: string; reason?: string } {
  const trimmed = answer.trim();
  const [word, ...rest] = trimmed.split(/\s+/);
  return { word: (word ?? "").toLowerCase(), reason: rest.join(" ") || undefined };
}

export interface ReviewContext {
  runId: string;
  decisions: DecisionsDocument;
  warnings: string[];
  coverageLine?: string;
}

export async function runReview(context: ReviewContext, io: ReviewIO): Promise<ReviewDocument> {
  const { decisions } = context;
  const groups = groupEvents(decisions);
  const summary = decisions.summary;
  io.print(`\n=== 人工确认 · ${context.runId} ===`);
  if (context.coverageLine) io.print(context.coverageLine);
  io.print(
    `候选 ${summary.candidates} 条：脚本过滤 ${summary.hard_dropped}，初筛淘汰 ${summary.triage_dropped}，` +
      `精判 ${summary.judged} → 入选 ${summary.selected} 条（${summary.selected_events} 个事件），待定 ${summary.pending} 条`,
  );
  for (const warning of context.warnings) io.print(`⚠ ${warning}`);

  const events: ReviewEvent[] = [];
  let index = 1;
  const selected = groups.filter((group) => group.decision === "selected");
  const pending = groups.filter((group) => group.decision === "pending");
  if (selected.length) io.print("\n--- 入选事件：回车=保留，n=剔除（可在 n 后写原因，如“n 常规功能更新”）---");
  for (const group of selected) {
    io.print(`\n${describe(group, index++)}`);
    const { word, reason } = parseAnswer(await io.ask("保留？[Y/n] "));
    const drop = word === "n" || word === "no";
    events.push({
      event_key: group.event_key,
      candidate_ids: group.records.map((record) => record.candidate_id),
      agent: "selected",
      human: drop ? "drop" : "keep",
      ...(drop && reason ? { reason } : {}),
    });
  }
  if (pending.length) io.print("\n--- 待定事件：y=照常撰写，回车=不写，只进待核验清单 ---");
  for (const group of pending) {
    io.print(`\n${describe(group, index++)}`);
    const { word, reason } = parseAnswer(await io.ask("撰写？[y/N] "));
    const keep = word === "y" || word === "yes";
    events.push({
      event_key: group.event_key,
      candidate_ids: group.records.map((record) => record.candidate_id),
      agent: "pending",
      human: keep ? "keep" : "skip",
      ...(reason ? { reason } : {}),
    });
  }

  const dropped = decisions.decisions.filter((record) => record.decision === "dropped");
  const droppedById = new Map(dropped.map((record) => [record.candidate_id, record]));
  let listed = false;
  io.print("\n--- 漏选检查：输入 l 查看全部淘汰条目；输入候选 id（空格分隔）补选；回车结束 ---");
  for (;;) {
    const answer = (await io.ask("补选？ ")).trim();
    if (!answer) break;
    if (answer.toLowerCase() === "l") {
      listed = true;
      for (const record of dropped) {
        io.print(`  ${record.candidate_id} [${record.reason_code ?? ""}] ${record.source ? `${record.source}：` : ""}${record.title}`);
      }
      continue;
    }
    for (const id of answer.split(/[\s,，]+/).filter(Boolean)) {
      const record = droppedById.get(id);
      if (!record) {
        io.print(`  ${id} 不在淘汰清单中，已忽略`);
        continue;
      }
      if (events.some((event) => event.candidate_ids.includes(id))) continue;
      const { reason } = parseAnswer(`x ${await io.ask(`  ${id} 漏选原因（可留空）：`)}`);
      events.push({
        event_key: record.event_key || `${record.source || "未知来源"}|${record.title.slice(0, 40)}`,
        candidate_ids: [id],
        agent: "dropped",
        human: "add",
        ...(reason ? { reason } : {}),
      });
      io.print(`  已补选 ${id}`);
    }
  }
  const added = events.some((event) => event.human === "add");
  return {
    run_id: context.runId,
    reviewed_at: new Date().toISOString(),
    events,
    missed_check: listed ? "full" : added ? "sampled" : "none",
  };
}
