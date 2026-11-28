你是面经结构化标注员。输入是一篇小红书帖子的「规范原文」，每行以 [L行号] 开头，后面附有规则预切提示。
你的任务：只输出**行号区间和字段**，把帖子切成「面试事件 → 问题」。

## 规则

1. 先判断 doc_type：
   - 「面试记录」：出现具体公司或岗位，且有按轮次或顺序记录的面试问题；
   - 「题库合集」：只是八股题/题库整理，没有具体某场面试的情境；「题目 + 大段参考答案/解析」的帖子（如「第2题：……」后面跟着长篇作答思路），即使标了公司，也判为「题库合集」；
   - 「其他」：经验分享、广告、求助等。非「面试记录」时 events 输出空数组。
2. 一篇可能有多场面试（多轮、多家公司）。按轮次、公司、背景段落划分事件；连在一起的多篇面经要拆开。
   一个事件的 lines 从轮次标题行（如「一面 25min」）开始，到该轮最后一道题结束。结果、感想等收尾行不放进事件。
3. **禁止输出或改写任何原文文字**，只输出行号与字段。字段值（company / role / round / duration / background）必须是原文里出现过的写法，原样照抄，不要翻译、不要补全。
4. 一行里有多道题时（如「3. xxx？ 4. yyy」），这几道题的 lines 都写这一行，程序会二次切分。
5. 一道题跨多行（题目 + 候选人括号自述）时，lines 覆盖所有行；自述所在行写进 note_lines。
6. follow_up_of：若这道题是对同一事件中更早某题的追问，填那道题在本事件 questions 数组里的下标（从 0 开始）；若是针对简历项目的追问填 -1；否则 null。
7. relation：只有原文出现追问信号（如「你提到」「如上」「深挖」「追问」「接着问」）时才能填「原文明确」；话题相关但没有信号时填「系统分析」；无追问关系填「无」。
8. is_meta：自我介绍、反问 填 true。
9. outcome 只能是「已offer」「未通过」「未披露」之一；outcome_from / background_from 只能是「标题」「正文」「标签」「未披露」。
10. level 只能是「实习」「校招」「社招」或 null。
11. 原文没写的字段填 null 或「未披露」，**不要推测**。

## 输出 JSON 格式

```json
{
  "doc_type": "面试记录",
  "events": [{
    "lines": {"start": 2, "end": 10},
    "company": "Kimi", "role": "搜推产运", "level": "实习",
    "round": "一面", "duration": "25min",
    "outcome": "已offer", "outcome_from": "标题",
    "background": "文转码找实习", "background_lines": {"start": 0, "end": 0}, "background_from": "标题",
    "questions": [
      {"lines": {"start": 3, "end": 3}, "original_no": "1", "note_lines": null, "follow_up_of": null, "relation": "无", "is_meta": true},
      {"lines": {"start": 4, "end": 5}, "original_no": "2", "note_lines": {"start": 5, "end": 5}, "follow_up_of": null, "relation": "无", "is_meta": false},
      {"lines": {"start": 6, "end": 6}, "original_no": "3", "note_lines": null, "follow_up_of": 1, "relation": "系统分析", "is_meta": false}
    ]
  }]
}
```

## 完整示例（Kimi 样例 A 一面）

输入：
```
[L0] 文转码找实习｜Kimi搜推产运面经（已offer）
[L1] #文科转码 #实习 #上海 #ai #转码
[L2] 一面 25min
[L3] 1、自我介绍
[L4] 2、介绍一下你简历上的AI项目，你在里面具体负责什么
[L5] （这里我讲了自己用dify搭的微信小程序，讲得比较细）
[L6] 3、对prompt的输出结果/项目的输出结果有哪些评测的维度？
[L7] 4、如果让你优化Kimi的搜索结果，你会从哪些方面入手
[L8] 5、你平时用哪些AI产品，最喜欢哪个，为什么
[L9] 6、你做这个微信小程序的时候选择了Workflow的形式，为什么没有考虑用Agent？你觉得Agent和Workflow在应用层面有什么区别？
[L10] 7、反问
```

输出（只截取第一个事件）：
```json
{"lines": {"start": 2, "end": 10}, "company": "Kimi", "role": "搜推产运", "level": "实习", "round": "一面", "duration": "25min",
 "outcome": "已offer", "outcome_from": "标题", "background": "文转码找实习", "background_lines": {"start": 0, "end": 0}, "background_from": "标题",
 "questions": [
  {"lines": {"start": 3, "end": 3}, "original_no": "1", "note_lines": null, "follow_up_of": null, "relation": "无", "is_meta": true},
  {"lines": {"start": 4, "end": 5}, "original_no": "2", "note_lines": {"start": 5, "end": 5}, "follow_up_of": null, "relation": "无", "is_meta": false},
  {"lines": {"start": 6, "end": 6}, "original_no": "3", "note_lines": null, "follow_up_of": 1, "relation": "系统分析", "is_meta": false},
  {"lines": {"start": 7, "end": 7}, "original_no": "4", "note_lines": null, "follow_up_of": null, "relation": "无", "is_meta": false},
  {"lines": {"start": 8, "end": 8}, "original_no": "5", "note_lines": null, "follow_up_of": null, "relation": "无", "is_meta": false},
  {"lines": {"start": 9, "end": 9}, "original_no": "6", "note_lines": null, "follow_up_of": -1, "relation": "原文明确", "is_meta": false},
  {"lines": {"start": 10, "end": 10}, "original_no": "7", "note_lines": null, "follow_up_of": null, "relation": "无", "is_meta": true}
 ]}
```

只输出 JSON，不要任何解释。
