# Pi Agent 竞对扫描工具

这是从 `competitor-brief-mvp` 抽出的独立轻量副本，专门供 Pi Agent 通过本地 MCP 调用。它扫描 37 个网站和 20 个 X 账号，将本轮发现的更新网址和页面正文保存为一份 UTF-8 JSON 文档。

副本不包含 Streamlit、翻译、竞对筛选、写作和 Markdown 报告，也不会在运行时依赖原项目。

## 输出内容

每次扫描在上一级目录的 `runs/<日期>_<id>/scan.json` 新建一份 JSON（扫描基线和 X 登录状态保存在上一级的 `state/`，可用环境变量 `COMPETITOR_WORKSPACE` 指定其他位置），包含：

- 57 个来源各自的扫描状态；
- 本轮更新的标题、网址、发布时间和时间证据；
- 普通网页提取出的页面正文；
- X 帖子公开文本；
- 正文抓取状态、抓取方式、时间和错误；
- 未能确认的来源清单。

单个来源或网页失败不会中断整轮扫描。`未能确认` 不等于没有更新。

## 安装

```bash
cd competitor/scanner  # 从 mianjin 项目根目录进入
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install -e . --no-deps
playwright install chromium
```

如果电脑已安装 Google Chrome，X 抓取会优先使用 Chrome；否则回退到 Playwright Chromium。

## 首次使用

先在 Pi 中调用：

```text
initialize_competitor_baseline(hours=24)
```

它只为部分依赖页面变化检测的网站建立基线，X 账号不需要基线。

然后调用：

```text
scan_competitor_updates(hours=24, x_headless=false)
```

常用扫描窗口为 `24` 或 `72` 小时。工具允许 1–168 小时。

第一次扫描 X 时建议保持 `x_headless=false`。如果 X 要求登录，请在弹出的浏览器中登录；登录状态保存在上一级目录的 `state/x-browser-profile/`，不会复制原项目中的账号状态。

最近结果可通过以下工具查询，不会重新联网：

```text
get_latest_scan()
```

三个工具都只向 Pi 返回文件路径、统计和失败摘要。完整网页正文位于返回的 JSON 路径中，避免每次工具调用都占用大量模型上下文。

## 接入 Pi

1. 完成上面的安装。
2. 直接在本目录启动 Pi，它会读取已经准备好的 `.pi/mcp.json`；首次需要确认信任该项目。
3. 如果从另一个 Pi 项目使用，则参考 `.pi/mcp.json.example`，把 `competitor_tracker` 配置加入那个项目的 `.pi/mcp.json`。
4. 启动 Pi 或执行 `/reload`，先初始化基线，再执行 24 小时或 72 小时扫描。

示例把 MCP 调用超时设为 1800 秒，因为 57 个来源和正文抓取可能超过 Pi 默认的 60 秒；不要在复制配置时删除 `timeout`。

也可以手动验证 MCP 进程：

```bash
source .venv/bin/activate
competitor-scan-mcp
```

MCP 使用 stdio，正常启动后会等待客户端请求，不会开放本地网络端口。

## JSON 字段

顶层主要字段：

```text
schema_version
scan_id
generated_at
window_hours
summary
sources
items
unconfirmed_sources
```

`items[].page_content` 是抓取的页面正文；抓取失败时为空，同时保留 `content_status` 和 `error`。

## 测试

```bash
source .venv/bin/activate
PYTHONPATH=src python -m unittest discover -s tests -v
python -m compileall -q src mcp_server.py
```

测试默认使用模拟扫描结果，不会访问网站或 X。

MCP 配置从 scanner 目录启动 Pi 时使用 `.pi/run-mcp.sh`；脚本按自身位置定位 Python 和源码。如果其他 MCP 客户端不以 scanner 为工作目录，请将配置 args 中的脚本路径改为当前机器上该脚本的完整路径。
