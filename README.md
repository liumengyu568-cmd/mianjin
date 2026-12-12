# 面筋 · 快来烤出属于你的面筋！

小红书上沉淀着大量一手面试经验。为了解决小红书信息流庞杂，用户难以集中注意力搜集面试经验的痛点，我做了“面筋”这个提效工具，以吐司面包机为品牌视觉元素，用户可以按企业和业务线搜集和整理小红书面经。项目本身内置了9个公司的现成面经库，嵌入了“问问面筋”功能，运用RAG方法检索已经归档的面经，帮助用户深度思考同一类技术问题、业务背景问题一般会如何被追问，从而”烤出属于自己的面筋“。工具中还内置“来点果酱”功能，这是一个竞对机器人，会给用户提供每日的一手办公Agent产品资讯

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


## 快速开始

```bash
cd mianjin
uv venv --python 3.11 .venv && uv pip install --python .venv/bin/python -r requirements.txt
cp .env.example .env          # 填 LLM_API_KEY（DeepSeek 或任意 OpenAI 兼容接口）
.venv/bin/python -m pytest    # 全部单测（不调用任何 API）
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



## 测试控制台（帮助用户管理已抓取的内容）

`scripts/run_server.py` 启动后打开 http://127.0.0.1:8000/admin：

- **① 发起抓取**：从右侧关键词池把未抓取的关键词移到左侧，点「加入抓取队列」。后台 worker 串行逐个关键词执行
  搜索 → 抓详情 →（本轮结束后）本地 OCR → 自动归库；每轮最多新增 N 篇，队列还有任务时按轮间隔自动开下一轮；
  遇到验证码 / 风控自动暂停，处理后点「继续」。首次使用勾选「显示浏览器」扫码登录。
- **② 查看抓取结果**：按状态筛选，点开看原样正文、图片、OCR 行、规范原文（带出处）。
- **③ 抓取归库**：手动对已抓取的帖子跑入库流水线（LLM / 纯规则切块，可指定从某阶段重跑）。



## 问问面筋：RAG 入口

首页搜索框提交问题，或在阅读页划选原文 →「问问面筋」，都会打开问答侧栏并调用原有 `rag_search_agent.run`。首页使用时效选择；划线提问默认不限时间、全库检索，也可选当前公司。摘录用于理解指代，来源公司不会自动变成硬过滤条件。

例如，读到阿里面经里关于 RAG 知识库的第 24 题时，可以划选这道题，问「其他公司怎么问类似问题？」。

![阿里面经原文中划线标记的第 24 题](docs/screenshots/08-highlight-note.jpg)

- `POST /api/v2/asks`：`{query, time_range, scope: "all" | "company", selection?: {postId, companyId, block, start, end, quote}}`，先保存原文笔记和独立提问记录，再启动后台 RAG。
- `GET /api/v2/asks/{id}`：查询进度、答案、原帖和出处；前端每秒读取一次，关闭侧栏后任务继续执行。
- `GET /api/v2/asks`：笔记本问答历史；重新打开复用已保存结果，不重新调用模型。
- `POST /api/v2/asks/{id}/retry`：失败、空结果或服务重启中断后重新查找；沿用原记录。



## 来点果酱 · Agent竞对动态追踪

可整理每日Agent产品动态、在清单中确认候选、编辑初稿并定稿、按日期阅读历史。原竞对项目已迁入 `competitor/`，全部运行数据和依赖留在本项目内。




