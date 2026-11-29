# 面筋 · 快来烤出属于你的面筋！

从小红书面经里检索真实面试问题：一页是**逐字保留原文**的帖子原文页，一页是每条结论都带出处的面经总结。
设计文档见 `docs/面筋_PRD_V1.0.md`、`docs/面筋_技术方案_V1.0.md`。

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

`scripts/run_server.py` 启动用户端（8000），`scripts/run_admin.py` 启动测试控制台（8001，抓取队列 worker 只在这里运行）：

| 地址 | 页面 |
| --- | --- |
| http://127.0.0.1:8000/ | 面筋主页（水彩手写版前端，`web/index.html` + `web/js/`），接口 `/api/v2/search`、`/api/v2/post/{id}` |
| http://127.0.0.1:8001/ | 测试控制台（独立服务 `scripts/run_admin.py`：抓取队列、查看结果、归库、人工通过、预筛效果） |
| http://127.0.0.1:8000/legacy | 旧版搜索页（对照用，接口 `/api/search`） |

前端说明与接口契约见 `docs/前端说明.md`；`web/config.js` 的 `mode` 改成 `demo` 可离线演示。
前端测试：`node --test tests/*.mjs`。后端适配层在 `api/routes_v2.py`，只做格式转换，不改原文。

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

`scripts/run_admin.py` 启动后打开 http://127.0.0.1:8001/：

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
