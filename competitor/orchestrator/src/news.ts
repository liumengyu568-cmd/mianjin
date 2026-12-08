/**
 * 把某次运行的 final.md 导出为网站用的 news.json。
 *
 *   npm run news                 # 最近一次运行
 *   npm run news -- 2026-11-24   # 指定运行 id（前缀即可）
 *
 * `npm run daily -- finalize` 结束时也会自动执行这一步。
 */
import { dirname, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { resolveRunDir } from "./pipeline/run.js";
import { exportNews } from "./pipeline/stages/news.js";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const runDir = resolveRunDir(root, process.argv[2]);
const { document, written } = exportNews(root, runDir);
console.log(`${document.date ?? "未识别日期"}：导出 ${document.items.length} 条新闻`);
for (const path of written) console.log(`  → ${relative(root, path)}`);
