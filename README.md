# 面筋 · 快来烤出属于你的面筋！

从小红书面经里检索真实面试问题：一页是**逐字保留原文**的帖子原文页，一页是每条结论都带出处的面经总结。
设计文档见 `docs/面筋_PRD_V1.0.md`、`docs/面筋_技术方案_V1.0.md`。

![面筋首页，可输入问题搜索或直接按回车浏览面经库](docs/screenshots/01-home.jpg)

## 产品展示

在面经库选择公司，就能按发布时间浏览面经。点击标题或「阅读原帖」即可查看面试问题和原帖图片。

<details open>
<summary>面经库 · 按公司浏览</summary>

![面经库中的公司目录](docs/screenshots/02-library.jpg)

</details>

<details>
<summary>KIMI 面经 · 展开查看完整列表</summary>

![按发布时间从新到旧排列的 KIMI 面经](docs/screenshots/03-kimi-list.jpg)

</details>

## 换设备后运行

在当前设备的 `mianjin` 目录执行：

```bash
bash scripts/setup_local.sh
bash scripts/start_local.sh
```

打开 http://127.0.0.1:8000 。安装脚本需要联网下载 Python 3.11、Python/Node 依赖与 Chromium；失效的虚拟环境会改名备份，保留 `.env`、数据库、图片和竞对历史。请勿把旧虚拟环境中的 Python 链接直接改成系统 Python 3.14，旧二进制依赖不兼容。

两个脚本都按自身位置查找项目，也可以从其他目录通过脚本完整路径启动。`MIANJIN_DATA_DIR` 的相对值以面筋根目录为基准，`COMPETITOR_WORKSPACE` 的相对值以 `competitor/` 为基准；两者支持 `~` 和明确指定的绝对目录。若配置了项目外目录，迁移时仍需单独复制并更新配置。

主项目的小红书登录状态默认位于当前用户的 `~/.xhs_browser_profile/`，本机模型缓存也不会随项目自动迁移；首次抓取可能需要重新登录，首次本地检索可能需要重新下载模型。

## 快速开始

```bash
cd mianjin
uv venv --python 3.11 .venv && uv pip install --python .venv/bin/python -r requirements.txt
cp .env.example .env          # 填 LLM_API_KEY（DeepSeek 或任意 OpenAI 兼容接口）
.venv/bin/python -m pytest    # 全部单测（不调用任何 API）
```

不抓取、不填 key 也能先看效果（用两篇 Kimi 样例 + 录制好的切块结果）：

```bash
.venv/bin/python scripts/seed_demo.py
.venv/bin/python scripts/run_server.py     # → http://127.0.0.1:8000
```

## 页面

`scripts/run_server.py` 启动后（端口 8000）：

| 地址 | 页面 |
| --- | --- |
| http://127.0.0.1:8000/ | 面筋主页（杂志风格前端，`web/index.template.html`，每次请求注入库里的最新面经） |
| http://127.0.0.1:8000/#notebook | 烘焙笔记本（在帖子原文里划线记的笔记，按公司分组，可导出 Markdown） |
| http://127.0.0.1:8000/admin | 测试控制台（抓取队列、查看结果、归库、人工通过、预筛效果） |
| http://127.0.0.1:8000/v3/ | 上一版前端（水彩手写版，`web_v3/`，对照用） |

前端由前端 Agent 以单文件 HTML 交付，导入方式与数据字段见 `docs/前端联调说明.md`：

```bash
.venv/bin/python scripts/import_frontend.py "/path/to/mianjin-complete.html"
```

## 抓取防风控与 DeepSeek 预筛

- **像人一样操作**：在搜索结果页用滚轮浏览、鼠标沿曲线移动后点开卡片，在弹窗里按正文长度和图片数停留阅读、翻图，再按 Esc 关闭；
  不再直接跳转帖子链接，不写死 User-Agent，图片用浏览器会话逐张下载。
- **节奏**：每轮最多 15 篇，换词休息 1–3 分钟，轮间隔 75 分钟上下浮动，每天最多 80 篇，只在 9:00–23:00 运行，触发验证码后冷却 6 小时
  （`config/policies.yaml` 的 `scrape` 段）。
- **点开前预筛**（`skills/scrape_prefilter.py`）：规则先排除已在库、视频、招聘/求助等标题、搬运；剩下的卡片一页一次交给 DeepSeek（温度 0）
  判断「面经 / 疑似 / 非面经」，按置信度和与搜索词的相关度排点击顺序；「疑似」只在还有预算时点；连续 8 张不值得点就提前换词；
  每周抽查 4 张被跳过的卡片估计漏检率。提示词示例直接取库里已入库 / 已归档的真实标题（`prompts/prefilter_v1.md`）。
- **搜索词运营**（`skills/scrape_keywords.py`）：统计每个词的有效入库率并标出低产出词；「AI 出词」按覆盖缺口让 DeepSeek 提新搜索词。
- 控制台「预筛效果」卡片显示精确率、漏检率和每个词的产出。

## 测试控制台（推荐）

`scripts/run_server.py` 启动后打开 http://127.0.0.1:8000/admin：

- **① 发起抓取**：从右侧关键词池把未抓取的关键词移到左侧，点「加入抓取队列」。后台 worker 串行逐个关键词执行
  搜索 → 抓详情 →（本轮结束后）本地 OCR → 自动归库；每轮最多新增 N 篇，队列还有任务时按轮间隔自动开下一轮；
  遇到验证码 / 风控自动暂停，处理后点「继续」。首次使用勾选「显示浏览器」扫码登录。
- **② 查看抓取结果**：按状态筛选，点开看原样正文、图片、OCR 行、规范原文（带出处）。
- **③ 抓取归库**：手动对已抓取的帖子跑入库流水线（LLM / 纯规则切块，可指定从某阶段重跑）。

## 真实数据流程（命令行）

```bash
# ① 抓取 + 本地 OCR（首次加 --no-headless 扫码登录，登录态存在 ~/.xhs_browser_profile/）
.venv/bin/python scripts/run_scrape.py --limit 20 --no-headless
# ②③ 规范原文 → 规则预切 → LLM 切块 → 校验 → 归一/聚类/画像 → 索引
.venv/bin/python scripts/run_build.py              # 加 --rule 走纯规则切块（无需 key）
# prompt 升级后回退重跑
.venv/bin/python scripts/run_build.py --rebuild-from chunked
# ④ 启动搜索
.venv/bin/python scripts/run_server.py
# 评测：先用 label_tool 生成 30 篇金标模板并人工修正，再出指标表
.venv/bin/python scripts/label_tool.py --sample 30
.venv/bin/python eval/report.py                    # → eval/reports/metrics.md
```

## 架构（B 分层）

```
api → agents → skills → domain / infra        （只能自上而下调用；skills 之间不互相 import）
```

| 模块 | 编排 | 能力（skills/） | 基础设施（infra/） |
| --- | --- | --- | --- |
| ① 抓取 | ingest_pipeline.scrape | scrape_search、scrape_fetch | browser、ocr |
| ② Memory | ingest_pipeline | memory_canonical | db |
| ③ Memory Core | ingest_pipeline | core_prechunk、core_chunker、core_validator、core_normalizer、core_consolidator、core_indexer | db、vector、llm、embedder |
| ④ Agentic RAG | rag_search_agent | rag_understand、rag_retrieve、rag_backtrack、rag_judge、rag_relax、rag_answer、rag_cite_check、rag_refine | vector、bm25、reranker、llm、tracer |

## 硬约束如何落地

- **抓取 / OCR 不用模型 API**：Playwright + 本地 PaddleOCR（回退 EasyOCR）。
- **LLM 只用于离线切块和线上理解/总结**：切块只返回行号和字段，原文由程序按行号截取（`core_validator.materialize`）；切块结果按 pipeline 版本缓存在 `chunk_cache` 表。
- **原文页逐字保留**：规范原文只做去首尾空白、合并连续空格；原文页只用检索回溯结果，不经过生成；`eval_answer.fidelity_check` 全库逐字自检。
- **总结防编造**：模型只看到带 qid 的原文；`rag_cite_check` 校验 qid 存在、quote 与正文「」引号都是原文子串，不通过重试 1 次后删除。

## 复用的开源能力

参考仓库 [xhs_research_and_classify](https://github.com/jolekjoker-dot/xhs_research_and_classify)：Playwright 持久化登录、风控检测、多候选选择器、
PaddleOCR/EasyOCR 双后端与头像过滤阈值、ModelScope 下载 gte-small-chinese 与 bge-reranker-v2-m3、RRF(k=60)、Trace/Span 追踪。
其余：SQLModel、ChromaDB、rank_bm25 + jieba、simhash、FastAPI + sse-starlette。

## 已知待办

- `tests/fixtures/kimi_a.txt`、`kimi_b.txt` 是按 PRD 附录**重建的样例**，拿到真实帖子原文后替换，并更新对应 `*.chunk.json` 与 `eval/gold/chunk/`。
- 小红书页面结构以 2026-11 为准；改版时只需改 `skills/scrape_*.py` 顶部的选择器常量。
- 「来点果酱」只有入口与占位页，等竞对追踪机器人接口确认后接入。

## 问问面筋：两个 RAG 入口

首页搜索框提交问题，或在阅读页划选原文 →「问问面筋」，都会打开问答侧栏并调用原有 `rag_search_agent.run`。首页使用时效选择；划线提问默认不限时间、全库检索，也可选当前公司。摘录用于理解指代，来源公司不会自动变成硬过滤条件。

例如，读到阿里面经里关于 RAG 知识库的第 24 题时，可以划选这道题，问「其他公司怎么问类似问题？」。

![阿里面经原文中划线标记的第 24 题](docs/screenshots/08-highlight-note.jpg)

- `POST /api/v2/asks`：`{query, time_range, scope: "all" | "company", selection?: {postId, companyId, block, start, end, quote}}`，先保存原文笔记和独立提问记录，再启动后台 RAG。
- `GET /api/v2/asks/{id}`：查询进度、答案、原帖和出处；前端每秒读取一次，关闭侧栏后任务继续执行。
- `GET /api/v2/asks`：笔记本问答历史；重新打开复用已保存结果，不重新调用模型。
- `POST /api/v2/asks/{id}/retry`：失败、空结果或服务重启中断后重新查找；沿用原记录。

SQLite 自动新增 `ask_records` 表，不改已有笔记字段。当前沿用单用户、本地单进程服务模式；后台任务不跨服务重启自动续跑，重开记录后可手动重试。无 LLM 配置时保留现有原文规则汇总。模型只引用检索结果中的有效 qid，原文与 AI 分析分别标记。

更新后需重启 Python 服务并刷新网页。接口回归：`.venv/bin/python -m pytest tests/test_ask.py tests/test_notes.py -q`。

## 来点果酱 · Agent竞对动态追踪

首页和页脚的“来点果酱”已接入 `#jam`。可整理每日动态、在清单中确认候选、编辑初稿并定稿、按日期阅读历史。原竞对项目已迁入 `competitor/`，全部运行数据和依赖留在本项目内。

网页写作沿用本项目的模型配置；后台不会跳过人工确认或把未定稿的 `final.md` 当成正式日报。当前由用户手动触发整理，不自动发送或定时扫描。安装、恢复及验证方式见 [竞对模块说明](competitor/README.md)。

### 图片路径与云盘迁移

图片文件保存在 `data/images/`，数据库 `images.path` 使用相对于项目根目录的路径，例如 `data/images/<帖子ID>/00.jpg`。新增图片在入库时自动规范化；图片接口与 OCR 始终按当前项目位置解析，不依赖启动命令所在目录。旧绝对路径仍可读取；显式配置项目外 `MIANJIN_DATA_DIR` 的环境需要另外迁移该目录。

旧库可在迁移前运行 `.venv/bin/python scripts/migrate_image_paths.py`：检查全部图片是否存在，将 SQLite 一致性备份写到 `data/backups/`，再用单个事务转换路径。遇到项目外或缺失的图片会停止，不会部分修改；重复运行不会重复转换。

上传云盘前停止服务及抓取任务，完整复制项目（包含 `data/` 和需要保留的配置）。下载到新目录后，图片不需要改路径；Python/Node 环境仍需按新机器重建。本次路径调整不涉及登录状态和模型缓存的迁移。
