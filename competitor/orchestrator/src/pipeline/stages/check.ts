import type { WriterEvent } from "../prompts.js";

export interface CheckItem {
  name: string;
  passed: boolean;
  details: string[];
}

export interface ChecksDocument {
  passed: boolean;
  items: CheckItem[];
}

const HEADER = /^\d{4} 年 \d{1,2} 月 \d{1,2} 日Agent竞对动态追踪更新包括：\s*$/;
const usable = (status: string) => status === "success" || status === "partial";

export function citedUrls(markdown: string): string[] {
  return [...markdown.matchAll(/\]\((https?:\/\/[^)\s]+)\)/g)].map((match) => match[1]);
}

/** Basic delivery checks on draft.md. Rule-based only; semantic checks come later. */
export function checkDraft(draft: string, events: WriterEvent[]): ChecksDocument {
  const items: CheckItem[] = [];

  const firstLine = draft.split("\n").find((line) => line.trim()) ?? "";
  items.push({
    name: "header",
    passed: HEADER.test(firstLine.trim()),
    details: HEADER.test(firstLine.trim()) ? [] : [`首行应为“YYYY 年 M 月 D 日Agent竞对动态追踪更新包括：”，实际为“${firstLine.slice(0, 60)}”`],
  });

  const allowed = new Set(events.flatMap((event) => event.sources.filter((source) => usable(source.content_status)).map((source) => source.url)));
  const known = new Set(events.flatMap((event) => event.sources.map((source) => source.url)));
  const cited = citedUrls(draft);
  const invalid = [...new Set(cited.filter((url) => !allowed.has(url)))].map((url) =>
    known.has(url) ? `${url}：该来源正文未抓取成功，不能作为引用` : `${url}：不在本次信源中`);
  items.push({ name: "source_urls", passed: invalid.length === 0, details: invalid });

  const citedSet = new Set(cited);
  const uncited = events
    .filter((event) => event.decision === "selected")
    .filter((event) => !event.sources.some((source) => usable(source.content_status) && citedSet.has(source.url)))
    .map((event) => `${event.event_key}：成稿中没有引用该事件的任何信源`);
  items.push({ name: "events_cited", passed: uncited.length === 0, details: uncited });

  return { passed: items.every((item) => item.passed), items };
}

export interface WriterVerdict {
  /** Reasons to regenerate; empty when the draft is good. */
  problems: string[];
  /** A real report (right header, no tool-call residue, cites at least one event) even if imperfect. */
  usable: boolean;
}

// Residue of the model trying to use tools it doesn't have (e.g. a <details> block with `cat references/...`).
const TOOL_RESIDUE = /<details>|<summary>|```(?:bash|sh|shell|zsh|console)\b|^\s*(?:\$\s*)?(?:cat|ls|curl|wget)\s+[\w./~-]/m;

/** Decide whether a writer reply can become draft.md, or must be regenerated. */
export function validateWriterOutput(text: string, events: WriterEvent[], outputTokens: number, minOutputTokens: number): WriterVerdict {
  const checks = checkDraft(text, events);
  const byName = Object.fromEntries(checks.items.map((item) => [item.name, item]));
  const problems: string[] = [];
  const residue = TOOL_RESIDUE.test(text);
  if (residue) problems.push("输出里出现了命令或 <details> 折叠块：你没有任何工具，参考资料已附在系统提示中，请直接写日报");
  if (!byName.header.passed) problems.push(...byName.header.details);
  if (!byName.events_cited.passed) problems.push(...byName.events_cited.details);
  if (outputTokens < minOutputTokens) problems.push(`输出只有 ${outputTokens} 个 token，明显少于 ${events.length} 个事件所需的篇幅`);
  const selected = events.filter((event) => event.decision === "selected");
  const uncited = byName.events_cited.details.length;
  const citesSomething = selected.length === 0 || uncited < selected.length;
  return { problems, usable: !residue && byName.header.passed && citesSomething };
}
