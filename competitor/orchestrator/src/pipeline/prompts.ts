/**
 * Prompt templates for the model stages. The rules themselves live in the Skill files
 * (.agents/skills/...); this module only frames each stage's task and output format.
 * Its hash is recorded in the manifest as `pipeline_prompts`.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";

import type { Candidate } from "./types.js";

const CLASSIFIER = ".agents/skills/competitor-classifier";
const WRITER = ".agents/skills/office-competitor-writing";

function read(root: string, path: string): string {
  return readFileSync(join(root, path), "utf8").replaceAll("飞书 Office 竞对动态追踪", "Agent竞对动态追踪").replaceAll("飞书 Office 竞对日报", "Agent竞对日报").trim();
}

/** Drop YAML front matter from a SKILL.md. */
function skillBody(text: string): string {
  return text.replace(/^---\n[\s\S]*?\n---\n/, "").trim();
}

export const TRIAGE_DROP_CODES = ["EVT", "CASE", "3RD", "TIP", "PR", "RCP", "SEC", "OFF", "SCI", "VC"] as const;
export const CATEGORIES = [
  "Collaboration",
  "Base",
  "aPaaS",
  "企业知识问答",
  "AI coding",
  "大模型公司",
  "通用 Agent",
  "个人 AI 问答",
  "行业玩家",
  "资讯网站",
] as const;

export function contentFlag(candidate: Pick<Candidate, "content_status" | "body_excerpt">): string {
  if (candidate.content_status === "success" || candidate.content_status === "partial") {
    return candidate.body_excerpt ? "" : "正文为空";
  }
  return `正文失败:${candidate.content_status}`;
}

export function indexLine(candidate: Candidate): string {
  const flag = contentFlag(candidate);
  return [candidate.candidate_id, candidate.source, candidate.title, flag].filter(Boolean).join(" | ");
}

export function triagePrompt(root: string, index: string, count: number): { system: string; user: string } {
  const system = `你是Agent竞对日报的初筛员。只根据来源和标题，判断每条候选是否值得进入正文精判。

${read(root, `${CLASSIFIER}/references/selection-rules.md`)}

## 本阶段任务（第一阶段：标题筛选）

- 只看来源和标题，不要臆测正文内容。
- 明确属于淘汰类型的标为 drop，并给出理由码：${TRIAGE_DROP_CODES.join("、")}。
- 其余全部进入精判（examine）。拿不准时进入精判。
- 每个候选 id 必须出现且只出现一次。

## 输出

只输出一个 JSON 代码块，不要其他文字：

\`\`\`json
{"examine": ["c_0004", "c_0005"], "drop": [{"id": "c_0001", "reason_code": "CASE"}]}
\`\`\``;
  const user = `以下是本次扫描的 ${count} 条候选，每行格式为 id | 来源 | 标题 | 正文状态（仅异常时标注）：\n\n${index}`;
  return { system, user };
}

export function judgeCandidateBlock(candidate: Candidate): string {
  const flag = contentFlag(candidate) || candidate.content_status;
  const excerpt = candidate.body_excerpt || "（无正文）";
  return `### ${candidate.candidate_id}
来源：${candidate.source}
标题：${candidate.title}
发布时间：${candidate.published_at ?? "未知"}
正文状态：${flag}${candidate.content_error ? `（${candidate.content_error}）` : ""}
正文摘要：${excerpt}`;
}

export function judgePrompt(
  root: string,
  candidates: Candidate[],
  maxEvents: number,
  feedback?: string,
): { system: string; user: string } {
  const system = `你是Agent竞对日报的筛选员。根据正文摘要，为每条候选给出最终去向。

${read(root, `${CLASSIFIER}/references/selection-rules.md`)}

## 判例

${read(root, `${CLASSIFIER}/references/examples.md`)}

## 本阶段任务（第二阶段：正文精判）

- 对下面每一条候选输出一个对象，字段：candidate_id、decision（selected | pending | dropped）、reason_code、reason（不超过 30 字）。
- decision 为 selected 或 pending 时，还必须给出：
  - category：赛道，取值之一 ${CATEGORIES.join("、")}；
  - dynamic_type：功能更新 | 新闻动态 | 行业动态 | 专家访谈；
  - cn_title：中文标题，“主体 + 动作 + 关键能力”，18–38 个汉字；
  - event_key：“主体|事件核心名词”。同一事件的多个来源必须使用完全相同的 event_key。
- 正文状态不是 success / partial 或正文为空的候选，不得判为 selected；属于高优先级的判为 pending。
- 入选事件（不同 event_key 的 selected）通常 4–6 个，最多 ${maxEvents} 个；超出时只保留最重要的，其余判为 dropped 并在 reason 中说明。

## 输出

只输出一个 JSON 代码块，内容是数组，不要其他文字：

\`\`\`json
[{"candidate_id": "c_0004", "decision": "selected", "category": "Collaboration", "dynamic_type": "功能更新", "cn_title": "……", "event_key": "Google|Gemini Omni 1.2 Flash", "reason_code": "HIGH_PRIORITY", "reason": "……"}]
\`\`\``;
  const blocks = candidates.map(judgeCandidateBlock).join("\n\n");
  let user = `以下 ${candidates.length} 条候选进入正文精判：\n\n${blocks}`;
  if (feedback) user += `\n\n## 上一次输出的问题\n\n${feedback}\n\n请修正后重新输出完整的 JSON 数组。`;
  return { system, user };
}

export interface WriterSource {
  candidate_id: string;
  title: string;
  url: string;
  content_status: string;
  page_content: string;
}

export interface WriterEvent {
  event_key: string;
  category: string;
  dynamic_type: string;
  cn_title: string;
  decision: "selected" | "pending";
  sources: WriterSource[];
}

const TECHNICAL = /coding|大模型|agent|sdk|api|mcp|模型/i;

export function writerPrompt(
  root: string,
  date: string,
  events: WriterEvent[],
  feedback?: string,
): { system: string; user: string } {
  const references = ["style-guide", "editorial-profile", "source-policy"];
  if (events.some((event) => TECHNICAL.test(`${event.category} ${event.cn_title} ${event.event_key}`))) {
    references.push("technical-accuracy");
  }
  const [year, month, day] = date.split("-").map(Number);
  const header = `${year} 年 ${month} 月 ${day} 日Agent竞对动态追踪更新包括：`;
  // The Skill is written for an interactive agent ("先读取 references/…", "读取飞书文档"…). Here the
  // model runs once with no tools, so the framing below must come first and override those steps;
  // otherwise the model "reads" a file by printing a command and stops (run 2026-11-24_68e98144eb3d).
  const system = `## 运行方式（优先于下文 Skill 中的任何操作步骤）

你现在以一次性生成模式运行：没有任何工具，不能读取文件、打开网页或飞书文档、执行命令，也不会有下一轮对话。
下文 Skill 中“读取 references/…”“读取飞书文档”“重新访问网页”“保留候选审计表”等步骤，在本流水线中已由程序完成或不适用：
- 需要的参考资料已全文附在下方“参考资料”部分，直接按其内容执行，不要再去读取；
- 信源正文在用户消息中，这是你唯一可用的事实来源；
- 正文不足、无法核验的内容不要尝试补读，写进末尾的待核验清单。

不要输出命令、代码块、<details> 折叠块，或“先读取……”“正在核验……”之类的过程说明。你的整个回复就是最终日报，第一行必须是：${header}

## 写作 Skill

${skillBody(read(root, `${WRITER}/SKILL.md`))}

## 参考资料（已附全文，无需也无法再读取）

${references.map((name) => `### references/${name}.md\n\n${read(root, `${WRITER}/references/${name}.md`)}`).join("\n\n")}

## 本次任务

你会收到用户已确认的事件及其信源正文。按写作规范中的“整日简报”结构写出今天的竞对日报：

- 首行写：${header}
- 按 赛道 → 公司 →【动态类型】→ 标题 → 正文 分层。
- 每个非待核验事件都必须写出，并至少引用一个它自己的信源。
- 只能引用下面列出、且正文状态为 success 或 partial 的 URL，格式为（[source](URL)），多个来源写（[source1](URL1)，[source2](URL2)）。不得引用任何其他链接。
- 事实、数字、产品名称一律以提供的信源正文为准；正文里没有的内容不要写。名称口径不一致时，标题使用正文中的名称，并在待核验清单中说明。
- 术语表中的缩写（如 MCP、CLI、SSO、RPO、ARR）首次出现时用短语解释。
- 日报末尾附“待核验清单”，列出 pending 事件以及正文不足的来源。
- 只输出日报 Markdown，不要解释过程；不要输出候选审计表（审计信息由程序生成）。`;

  const blocks = events.map((event, index) => {
    const sources = event.sources.map((source) => `- ${source.candidate_id}｜${source.title}
  URL：${source.url}
  正文状态：${source.content_status}
  正文：
${source.page_content ? source.page_content.split("\n").map((line) => `    ${line}`).join("\n") : "    （无正文）"}`).join("\n");
    return `## 事件 ${index + 1}${event.decision === "pending" ? "（待核验）" : ""}
event_key：${event.event_key}
赛道：${event.category}
动态类型：${event.dynamic_type}
建议标题：${event.cn_title}
信源：
${sources}`;
  });
  let user = `日期：${date}\n共 ${events.length} 个事件。\n\n${blocks.join("\n\n")}`;
  if (feedback) {
    user += `\n\n## 上一次输出的问题\n\n${feedback}\n\n请修正后重新输出完整的日报。直接从首行“${header}”开始，不要输出任何过程或命令。`;
  }
  return { system, user };
}

/** Pull the JSON payload out of a model reply (fenced block first, then the outermost brackets). */
export function extractJson<T>(text: string): T {
  const fenced = /```(?:json)?\s*\n([\s\S]*?)\n```/i.exec(text);
  const candidates = fenced ? [fenced[1]] : [];
  const firstBrace = text.search(/[[{]/);
  if (firstBrace >= 0) {
    const open = text[firstBrace];
    const close = open === "[" ? "]" : "}";
    candidates.push(text.slice(firstBrace, text.lastIndexOf(close) + 1));
  }
  for (const candidate of candidates) {
    try {
      return JSON.parse(candidate) as T;
    } catch {
      // try the next candidate
    }
  }
  throw new Error(`模型输出中没有可解析的 JSON：${text.slice(0, 200)}`);
}
