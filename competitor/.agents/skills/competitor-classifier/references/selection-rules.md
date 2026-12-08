# 竞对筛选规则

## 基本门槛

标准偏严格：约 75 条日常候选通常只入选 4–6 条。默认淘汰，但证据不足的高优先级事件进入待核验，不得静默丢弃。

## 竞对名单

- **A 类·大模型公司**：OpenAI、ChatGPT、Codex、Anthropic、Claude、Google Gemini。
- **A 类·Collaboration**：Notion、Microsoft 365、Copilot、Google Workspace、钉钉、千问办公、腾讯 WorkBuddy、monday.com、Smartsheet。
- **A 类·Base**：Airtable。
- **A 类·企业知识问答**：Glean、Atlassian、Rovo、Jira、Confluence、Bitbucket、Loom。
- **A 类·AI coding**：Cursor、Replit、Lovable。
- **A 类·通用 Agent**：Manus、Genspark。
- **A 类·个人 AI 问答**：Perplexity。
- **B 类·行业玩家**：Meta、NVIDIA、Amazon/AWS、Apple、阿里/千问、腾讯/混元、DeepSeek、Kimi、MiniMax、阶跃星辰、蚂蚁、美团、小米。B 类只收重大事件。

## 高优先级主题

- 主动式、长时运行、Computer Use、多 Agent、Agent SDK、沙箱等 Agent 能力；
- 文档、PPT、表格、PDF 的生成与编辑；
- 会议纪要、知识库、企业搜索和数据分析；
- 分享 Agent 对话、给 Agent 派任务等人机协作；
- 权限、审计、连接器、MCP、私有化和 BYOC 部署；
- 模型路由、计费、新模型、评测集、训练和安全方法；
- 新硬件或新的产品入口。

## 第一阶段：标题筛选

程序已经处理 `/shorts/`、纯时长标题、部分活动、汇总和公关硬规则。模型继续判断以下语义类别：

| 理由码 | 淘汰类型 |
| --- | --- |
| EVT | 营销活动、参会、展位、直播预告，没有新产品事实 |
| CASE | 客户案例、效率故事、员工采用案例 |
| 3RD | 只是把其他公司的模型接入本公司产品 |
| TIP | 教程、技巧、用户作品展示 |
| PR | 招聘、奖项、办公地点、常规品牌公关 |
| RCP | 周报、更新汇总、路线图汇总 |
| SEC | 常规漏洞修复和安全通告 |
| OFF | 与 AI 办公、协作或重点竞对无关 |
| SCI | 蛋白质、药物、量子等无关科研内容 |
| VC | 非 AI 办公的小额投资方公告 |

The Verge、monday.com、Smartsheet、Workspace Updates Blog、No Priors YouTube、Atlassian X、Air Street Press、Go-Planet、Microsoft 365 X、a16z News & Content 属于低先验来源；只有标题明确命中高优先级主题时才进入正文精判。

新闻站只有在标题主角属于 A/B 类公司，且涉及新模型、重大 Agent 或办公产品、财报 AI 数据、IPO 或数十亿美元级融资时进入精判。Crunchbase 的每周最大融资汇总可以保留。

## 第二阶段：正文筛选

先判断 `dynamic_type`：

- **功能更新**：A 类公司已上线、开放预览或给出明确上线时间的新能力，能够说明新增了什么。
- **新闻动态**：A 类公司的财报、用户规模、IPO、战略信息或有具体方法论的工程与安全披露。
- **行业动态**：B 类重大事件、大额融资汇总或围绕 A 类公司的重大资本事件。
- **专家访谈**：有明确嘉宾和长内容，主题为 Agent 落地或企业 AI 商业化，并有可提炼观点。

结论：

- `selected`：符合上述类型并命中高优先级主题，或属于明确的重要新闻、行业动态和专家访谈。
- `pending`：真实更新但正文不足、开放状态不明、信源受限或判断存在实质不确定性。
- `dropped`：不符合主题或只是营销、公关、客户案例、教程和重复信息，正文淘汰可使用 `NOSUB`。

## 类目值

`category` 使用：`大模型公司`、`Collaboration`、`Base`、`企业知识问答`、`AI coding`、`通用 Agent`、`个人AI问答`、`资讯网站`、`播客`。

B 类公司和新闻站报道的行业信息使用 `资讯网站`；播客访谈使用 `播客`。
