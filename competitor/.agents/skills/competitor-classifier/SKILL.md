---
name: competitor-classifier
description: 筛选飞书 Office、AI 办公、协作产品和 Agent 领域的扫描候选；用于判断哪些动态应入选竞对日报、哪些待核验或淘汰，以及复核漏选和重复事件。
---

# 竞对动态筛选

从扫描 JSON 中挑出值得进入“飞书 Office 竞对动态追踪”的条目。默认淘汰；信息不足时进入待核验，不能根据标题补造正文。

## 准备输入

收到扫描工具返回的 `output_path` 后，先运行：

```bash
python3 "<skill-directory>/scripts/prepare_candidates.py" "<output_path>"
```

`<skill-directory>` 是当前 `SKILL.md` 所在目录；执行前将其替换为 Pi 提供的实际 Skill 路径。脚本会在扫描文件所在的运行目录（`runs/<日期>_<id>/`）生成 `candidates.json`，完成 URL 去重、低风险硬过滤和正文压缩。不要直接把整份扫描 JSON 或全部正文加入模型上下文。

## 两阶段判断

1. 读取候选 JSON 的 `hard_dropped`，保留其结果用于审计，不重复判断。
2. 第一阶段只使用 `candidate_id`、来源、标题和 URL，把候选标为进入正文精判或淘汰。拿不准时进入正文精判。
3. 第二阶段只读取幸存候选的 `body_excerpt`、`content_status` 和错误信息，给出 `selected`、`pending` 或 `dropped`。
4. 按 `event_key` 识别同一事件；多个来源均保留，但使用相同 `event_key`。

判断前读取 [references/selection-rules.md](references/selection-rules.md)。遇到边界情况时再读取 [references/examples.md](references/examples.md)。

## 证据规则

- `content_status` 为 `failed`、`unsupported` 或正文为空时，不得判定正文已核验；高优先级项目标记 `pending`。
- AI 原生公司的真实产品更新，以及财报、并购、融资、人事和 C-Level 重要信息，不得静默删除。
- 传统 Office/协作产品的小功能可以淘汰，除非改变核心工作流、权限边界、产品形态或商业化方式。
- 每个候选必须有明确去向和简短理由码。

## 输出

在同一运行目录保存 `decisions.json`：

```json
{
  "scan_id": "...",
  "classifier_version": "v2-pi",
  "decisions": [
    {
      "candidate_id": "c_0001",
      "url": "https://...",
      "decision": "selected",
      "category": "AI coding",
      "dynamic_type": "功能更新",
      "cn_title": "主体+动作+关键能力",
      "event_key": "主体|事件核心名词",
      "reason_code": "HIGH_PRIORITY",
      "reason": "命中 Agent SDK 高优先级主题"
    }
  ]
}
```

`decision` 只允许 `selected`、`pending`、`dropped`。`dropped` 也必须保存，但可只保留候选 ID、URL、理由码和理由。完成后向用户展示入选、待定、硬过滤和未能确认数量，等待确认；未经确认不得进入竞对撰写。
