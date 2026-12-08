# Agent竞对动态追踪 · 来点果酱

此目录由原竞对项目迁入，代码、扫描配置、筛选与写作规则、依赖、历史运行和浏览器状态均在 `mianjin` 内。原目录保留作备份，运行不引用它。

## 网页入口

在 `mianjin` 目录执行：

```bash
.venv/bin/python scripts/run_server.py
```

打开 `http://127.0.0.1:8000/#jam`，或点击首页、页脚的“来点果酱”。

- **整理今日动态**：扫描最近 24 小时，筛选完成后暂停。没有基线时先“初始化追踪”，完成后再次点击整理。
- **挑选事件**：推荐、待定、已淘汰三个清单；多个来源按事件合并。勾选自动保存；正文未获取的事件无法勾选。点击“确认并生成”才开始写作。
- **确认稿件**：默认预览正文，点击“编辑正文”编辑 Markdown。保留首行日期和 `- 【功能更新】标题` / 缩进摘要的结构及引用链接。可保存草稿；确认定稿时重新校验日期、来源和事件引用。
- **阅读历史**：只展示 `manifest.json` 中 finalize 为 done 且成功导出的日报。已有 final.md 不等于已定稿。旧标题在展示时转换成 Agent竞对动态追踪，原始扫描证据不变。
- 任务在后台独立进程执行，关闭网页不会取消。失败后在日报入口继续；覆盖率不足时须明确选择接受不完整来源。未提交人工确认的任务不能靠“继续”跳过确认。

当前采用手动触发每日整理，不自动定时扫描、自动确认或发送日报。

## 模型与依赖

网页任务沿用 `mianjin/.env` 的 `LLM_API_KEY`（或 `DEEPSEEK_API_KEY`）、`LLM_BASE_URL`、`LLM_MODEL`，通过 OpenAI 兼容接口调用。可选 `JAM_LLM_BASE_URL`、`JAM_LLM_MODEL` 或 `JAM_TRIAGE_MODEL` / `JAM_JUDGE_MODEL` / `JAM_WRITE_MODEL`。网页不依赖用户全局 Pi 模型配置；保留的终端命令仍使用原 Pi 适配器。

在新的机器上安装（在 competitor 目录）：

```bash
npm ci
python3 -m venv scanner/.venv
scanner/.venv/bin/python -m pip install -e scanner
scanner/.venv/bin/python -m playwright install chromium
```

换设备后建议在 mianjin 根目录运行 `bash scripts/setup_local.sh`，为当前机器重建 Python 环境并安装 Node 依赖。扫描器 X 登录状态在 `state/x-browser-profile`；它及 `runs/` 均不进入 git。配置中的 Python 路径相对于此目录，不要填写旧项目绝对路径。

## 文件与接口

- `orchestrator/src/web.ts`：非交互网页任务入口，支持 scan、baseline、review、resume、finalize。
- `../infra/competitor_runner.py`：运行目录读取、事件分组、文件锁、版本检查、后台进程启动。
- `../scripts/jam_worker.py`：独立后台任务、退出状态及超时清理。
- `../api/routes_jam.py`：`/api/jam` 接口；`../web_bridge/jam.js` / `jam.css`：极简杂志风界面。
- `runs/<日期>_<id>/`：原 scan / decisions / review / draft / final / news 等；网页额外保存 review.selection.json（未提交选择）和 review.submission.json（提交快照）。
- `state/web-job.json`、`web-worker.log`：当前网页任务状态及本地日志。

同一时间只执行一个网页任务。修改草稿时通过 revision 防止旧页面覆盖新版本；重复确认会被拒绝。不要在网页任务运行期间并行执行终端流水线。

## 验证

```bash
npm run typecheck
npm test
# 回到 mianjin：
.venv/bin/python -m pytest tests/test_jam.py tests/test_content.py tests/test_follow.py tests/test_ask.py -q
```

`orchestrator/test/web.test.ts` 使用假模型和假扫描器验证暂停、确认、定稿、引用校验及零事件日报，不请求外网，也不改变迁入的历史记录。
