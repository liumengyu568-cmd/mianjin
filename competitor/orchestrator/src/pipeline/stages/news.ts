import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { basename, isAbsolute, join, resolve } from "node:path";

/**
 * 把定稿 final.md 解析成网站用的 news.json。
 *
 * 兼容两种日报写法：
 *   A. `## 分类` / `### 公司` / `- 【功能更新】标题` / `  - 摘要（[source](url)）`
 *   B. `- 【行业动态】2026 年 11 月 23 日行业动态` / `  - 标题` / `    - 摘要（[source](url)）`
 * 「待核验清单」及之后的内容不导出。
 */

export interface NewsLink {
  label: string;
  url: string;
}

export interface NewsItem {
  id: string;
  date: string | null;
  category: string | null; // ## 分类，如「大模型公司」「AI coding」
  company: string | null; // ### 公司，如「OpenAI」
  tag: string | null; // 【功能更新】【新闻动态】……
  title: string;
  summary: string;
  source: string | null; // 第一条链接的站点名
  links: NewsLink[];
  perspective: string | null; // 「她的视角」，可选，由人或模型另行补充
}

export interface NewsDocument {
  date: string | null;
  heading: string;
  generated_at: string;
  run_id: string | null;
  items: NewsItem[];
}

const SITE_NAMES: Record<string, string> = {
  "techcrunch.com": "TechCrunch",
  "x.com": "X",
  "twitter.com": "X",
  "openai.com": "OpenAI",
  "blog.google": "Google Blog",
  "anthropic.com": "Anthropic",
  "claude.com": "Anthropic",
  "theverge.com": "The Verge",
  "36kr.com": "36氪",
};

const LINK = /\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g;
const DATE = /(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日/;
const TAG = /^【([^】]+)】\s*(.*)$/;

export function siteName(url: string): string | null {
  try {
    const host = new URL(url).hostname.replace(/^www\./, "");
    for (const [domain, name] of Object.entries(SITE_NAMES)) {
      if (host === domain || host.endsWith(`.${domain}`)) return name;
    }
    return host;
  } catch {
    return null;
  }
}

function isoDate(text: string): string | null {
  const m = DATE.exec(text);
  if (!m) return null;
  return `${m[1]}-${m[2].padStart(2, "0")}-${m[3].padStart(2, "0")}`;
}

/** 去掉摘要末尾的（[source](…)，[source2](…)）引用括号。 */
function stripCitation(text: string): string {
  return text
    .replace(/[（(]\s*(\[[^\]]+\]\([^)]+\)\s*[，,、;；]?\s*)+[）)]\s*$/, "")
    .replace(LINK, "$1")
    .trim();
}

export function parseFinalMarkdown(markdown: string, options: { runId?: string | null; now?: Date } = {}): NewsDocument {
  const lines = markdown.replace(/\r\n/g, "\n").split("\n");
  const heading = lines.find((line) => line.trim())?.trim() ?? "";
  const date = isoDate(heading);

  const items: NewsItem[] = [];
  let category: string | null = null;
  let company: string | null = null;
  let section: { tag: string; depth: number } | null = null; // 写法 B 的分组
  let current: NewsItem | null = null;
  let currentDepth = -1;

  const push = () => {
    if (current && current.title) items.push(current);
    current = null;
    currentDepth = -1;
  };

  for (const raw of lines) {
    const line = raw.replace(/\t/g, "  ");
    const text = line.trim();
    if (/^待核验清单/.test(text) || /^#{1,6}\s*待核验/.test(text)) break;
    if (!text || text === "---") continue;

    const h = /^(#{1,6})\s+(.*)$/.exec(text);
    if (h) {
      push();
      section = null;
      if (h[1].length <= 2) {
        category = h[2].trim();
        company = null;
      } else {
        company = h[2].trim();
      }
      continue;
    }

    const bullet = /^(\s*)[-*+]\s+(.*)$/.exec(line);
    if (!bullet) continue; // 「资讯网站」之类的普通行
    const depth = Math.floor(bullet[1].length / 2);
    const body = bullet[2].trim();
    const links = [...body.matchAll(LINK)].map((m) => ({ label: m[1], url: m[2] }));

    // 摘要：比标题更深、且带引用链接（或标题后紧跟的第一段文字）
    if (current && depth > currentDepth && (links.length || !current.summary)) {
      const summary = stripCitation(body);
      current.summary = current.summary ? `${current.summary}\n${summary}` : summary;
      current.links.push(...links);
      current.source ??= links[0] ? siteName(links[0].url) : null;
      continue;
    }

    const tagged = TAG.exec(body);
    if (tagged) {
      const rest = tagged[2].trim();
      // 写法 B：「【行业动态】2026 年 11 月 23 日行业动态」是分组标题，不是新闻
      if (!rest || (DATE.test(rest) && rest.replace(DATE, "").trim().length <= 6)) {
        push();
        section = { tag: tagged[1], depth };
        continue;
      }
      push();
      current = newItem(rest, tagged[1]);
      currentDepth = depth;
      continue;
    }

    if (section && depth > section.depth && !links.length) {
      push();
      current = newItem(body, section.tag);
      currentDepth = depth;
      continue;
    }
    // 其他（如「- TechCrunch」信源列表）忽略
  }
  push();

  function newItem(title: string, tag: string | null): NewsItem {
    return {
      id: "",
      date,
      category,
      company,
      tag,
      title: title.trim(),
      summary: "",
      source: null,
      links: [],
      perspective: null,
    };
  }

  items.forEach((item, index) => {
    item.id = `${date ?? "undated"}-${String(index + 1).padStart(2, "0")}`;
  });

  return {
    date,
    heading,
    generated_at: (options.now ?? new Date()).toISOString(),
    run_id: options.runId ?? null,
    items,
  };
}

// ------------------------------------------------------------ export


/**
 * 网站数据目录：默认是 agent 根目录下的 `site/`。
 * 以后有了网站仓库，在 pipeline.config.json 里加 `"site": {"newsDir": "../my-site/public/data"}` 即可改到那里。
 */
export function newsDir(root: string): string {
  try {
    const raw = JSON.parse(readFileSync(join(root, "pipeline.config.json"), "utf8")) as { site?: { newsDir?: string } };
    const dir = raw.site?.newsDir;
    if (dir) return isAbsolute(dir) ? dir : resolve(root, dir);
  } catch {
    // 没有配置文件或解析失败时用默认目录
  }
  return join(root, "site");
}

function writeJsonAtomic(path: string, value: unknown): void {
  const temporary = `${path}.tmp`;
  writeFileSync(temporary, `${JSON.stringify(value, null, 2)}\n`, "utf8");
  renameSync(temporary, path);
}

/**
 * 读取 runDir/final.md，写出：
 *   runDir/news.json             这次运行的存档
 *   <newsDir>/news.json          网站读取的「今天」
 *   <newsDir>/news/<日期>.json   按日期的历史，留给以后做「新闻库」
 * 已有的 perspective（她的视角）按标题保留，不会被重新导出覆盖。
 */
export function exportNews(root: string, runDir: string): { document: NewsDocument; written: string[] } {
  const finalPath = join(runDir, "final.md");
  if (!existsSync(finalPath)) throw new Error(`找不到 ${finalPath}`);
  const document = parseFinalMarkdown(readFileSync(finalPath, "utf8"), { runId: basename(runDir) });

  const dir = newsDir(root);
  const dated = join(dir, "news", `${document.date ?? basename(runDir)}.json`);
  if (existsSync(dated)) {
    try {
      const previous = JSON.parse(readFileSync(dated, "utf8")) as NewsDocument;
      const kept = new Map(previous.items.filter((item) => item.perspective).map((item) => [item.title, item.perspective]));
      for (const item of document.items) item.perspective ??= kept.get(item.title) ?? null;
    } catch {
      // 旧文件损坏就直接覆盖
    }
  }

  mkdirSync(join(dir, "news"), { recursive: true });
  const written = [join(runDir, "news.json"), dated, join(dir, "news.json")];
  for (const path of written) writeJsonAtomic(path, document);
  return { document, written };
}
