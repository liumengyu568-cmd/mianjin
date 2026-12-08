import type { WriterEvent, WriterSource } from "../prompts.js";
import type { DecisionsDocument, ReviewDocument } from "../types.js";

interface ScanItem {
  url: string;
  title?: string;
  page_content?: string;
  content_status?: string;
}

export function writerEvents(
  decisions: DecisionsDocument,
  review: ReviewDocument,
  scanItems: ScanItem[],
  maxChars: number,
): WriterEvent[] {
  const records = new Map(decisions.decisions.map((record) => [record.candidate_id, record]));
  const items = new Map(scanItems.map((item) => [item.url, item]));
  const events: WriterEvent[] = [];
  for (const event of review.events) {
    if (event.human !== "keep" && event.human !== "add") continue;
    const members = event.candidate_ids.map((id) => records.get(id)).filter((record) => record !== undefined);
    if (!members.length) continue;
    const head = members.find((record) => record.cn_title) ?? members[0];
    const sources: WriterSource[] = members.map((record) => {
      const item = items.get(record.url);
      const text = item?.page_content ?? "";
      return {
        candidate_id: record.candidate_id,
        title: record.title,
        url: record.url,
        content_status: item?.content_status ?? "unknown",
        page_content: text.length > maxChars ? `${text.slice(0, maxChars)}…（已截断）` : text,
      };
    });
    events.push({
      event_key: event.event_key,
      category: head.category ?? "（人工补选，请按正文判断赛道）",
      dynamic_type: head.dynamic_type ?? "（人工补选，请按正文判断类型）",
      cn_title: head.cn_title ?? head.title,
      decision: "selected",
      sources,
    });
  }
  return events;
}
