import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

import { exportNews, parseFinalMarkdown } from "../src/pipeline/stages/news.js";

const GROUPED = `2026 年 11 月 24 日Agent竞对动态追踪更新包括：

## 大模型公司

### OpenAI
- 【功能更新】OpenAI 推出 Shirudo
  - OpenAI 与 Cisco 推出开源运行时 Shirudo。（[source1](https://openai.com/index/introducing-shirudo)，[source2](https://x.com/OpenAI/status/1)）

- 【新闻动态】OpenAI 发布 GPT-6 Cyber 研究
  - 单次运行验证了 948 个 bug。（[source](https://x.com/OpenAI/status/2)）

## AI coding

### Anthropic
- 【功能更新】Anthropic 推出 Claude Ship
  - 一套自动化代码审查的 agent 套件。（[source](https://techcrunch.com/2026/11/23/claude-ship)）

---

待核验清单：

- 【功能更新】不应被导出
`;

const SECTIONED = `2026 年 11 月 23 日Agent竞对动态追踪更新包括：

资讯网站
- TechCrunch
- 【行业动态】2026 年 11 月 23 日行业动态
  - Anthropic IPO 前获多家基金大额押注
    - TechCrunch 报道称……（[source](https://techcrunch.com/2026/11/22/anthropic-ipo)）
- 【新闻动态】2026 年 11 月 23 日新闻动态
  - OpenAI 首席科学家提出以困惑度作为衡量指标
    - Jakub Pachocki 发文建议……（[source](https://techcrunch.com/2026/11/22/perplexity)）

待核验清单
- 无 pending 事件或正文不足的来源。
`;

test("parses grouped final.md (## 分类 / ### 公司 / 【标签】标题)", () => {
  const doc = parseFinalMarkdown(GROUPED);
  assert.equal(doc.date, "2026-11-24");
  assert.deepEqual(
    doc.items.map((i) => [i.category, i.company, i.tag, i.title, i.source]),
    [
      ["大模型公司", "OpenAI", "功能更新", "OpenAI 推出 Shirudo", "OpenAI"],
      ["大模型公司", "OpenAI", "新闻动态", "OpenAI 发布 GPT-6 Cyber 研究", "X"],
      ["AI coding", "Anthropic", "功能更新", "Anthropic 推出 Claude Ship", "TechCrunch"],
    ],
  );
  assert.equal(doc.items[0].summary, "OpenAI 与 Cisco 推出开源运行时 Shirudo。");
  assert.equal(doc.items[0].links.length, 2);
  assert.equal(doc.items[0].id, "2026-11-24-01");
});

test("parses sectioned final.md (【分组】日期 / 标题 / 摘要) and skips the source list", () => {
  const doc = parseFinalMarkdown(SECTIONED);
  assert.equal(doc.date, "2026-11-23");
  assert.deepEqual(
    doc.items.map((i) => [i.tag, i.title, i.source]),
    [
      ["行业动态", "Anthropic IPO 前获多家基金大额押注", "TechCrunch"],
      ["新闻动态", "OpenAI 首席科学家提出以困惑度作为衡量指标", "TechCrunch"],
    ],
  );
  assert.equal(doc.items[1].summary, "Jakub Pachocki 发文建议……");
});

test("exportNews writes run, dated and latest files and keeps existing perspectives", () => {
  const root = mkdtempSync(join(tmpdir(), "news-"));
  const runDir = join(root, "runs", "2026-11-24_abc");
  mkdirSync(runDir, { recursive: true });
  writeFileSync(join(runDir, "final.md"), GROUPED);

  const first = exportNews(root, runDir);
  assert.equal(first.written.length, 3);
  const dated = join(root, "site", "news", "2026-11-24.json");
  const saved = JSON.parse(readFileSync(dated, "utf8"));
  saved.items[0].perspective = "一句她的视角";
  writeFileSync(dated, JSON.stringify(saved));

  const second = exportNews(root, runDir);
  assert.equal(second.document.items[0].perspective, "一句她的视角");
  assert.equal(JSON.parse(readFileSync(join(root, "site", "news.json"), "utf8")).items[0].perspective, "一句她的视角");
});
