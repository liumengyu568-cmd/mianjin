# Pi 竞对扫描工具设计

## 目标

从现有竞对追踪项目创建一个完全独立的轻量副本，供 Pi Agent 通过本地 MCP 调用。一次调用扫描 37 个网站和 20 个 X 账号，抓取本轮更新页面的正文，并生成一份 UTF-8 JSON 文档。

## 范围

- 支持 24 或 72 小时扫描窗口，同时允许 1–168 小时供调试。
- 保留网站扫描、X 扫描、页面正文提取、状态缓存和原子 JSON 输出。
- 提供 `initialize_competitor_baseline`、`scan_competitor_updates` 和 `get_latest_scan` 三个 MCP 工具。
- 单个来源或正文抓取失败不得中断整轮；失败状态进入 JSON。
- X 帖正文使用扫描得到的帖子文本；不展开 X 帖中的外部链接。
- MCP 返回输出路径、统计和失败摘要，不把所有正文重复放入 Agent 上下文。

## 非目标

- 不包含 Streamlit、翻译、卡片、筛选、竞对撰写、Markdown 报告和人工选择。
- 不复制浏览器登录凭据；副本使用自己的 X 浏览器状态目录。
- 不修改或运行时依赖原项目。

## 结构

- `src/competitor_scan_tool/scanner.py`：网站与 X 扫描编排。
- `src/competitor_scan_tool/content.py`：更新页面正文抓取。
- `src/competitor_scan_tool/exporter.py`：稳定 JSON 结构和原子输出。
- `src/competitor_scan_tool/mcp_server.py`：Pi 可调用的 MCP 服务。
- `src/competitor_scan_tool/vendor/`：从现有项目抽出的扫描器实现。
- `config/`：37 个网站和 20 个 X 账号配置。
- `data/`：扫描状态、X 浏览器状态和正文缓存。
- `output/scans/`：每次调用生成的 JSON 文档。

## JSON 合约

顶层包含 `schema_version`、`scan_id`、`generated_at`、`window_hours`、`summary`、`sources`、`items` 和 `unconfirmed_sources`。`items` 中每条更新包含来源、标题、URL、发布时间、时间证据、页面正文、正文状态、抓取方式、抓取时间和错误。

## 安全与运行

MCP 使用 stdio，不开放网络端口。X 默认采用可见浏览器以降低被拦截概率；首次使用可能需要用户在副本自己的 Chrome 状态目录中登录。扫描只访问配置中的公开来源和本轮发现的更新 URL。
