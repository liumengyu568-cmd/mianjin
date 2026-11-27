"""④ 第 7 步：生成总结 / 回答（§7.3）。

输入只有带 qid 的原文题目 + 语义层画像；sample_note 由程序计算后传给模型，不让模型自己数。
未配置 LLM 时走规则兜底：用画像与原文拼出「流程」「高频考点」两块（全部可溯源）。
"""
from __future__ import annotations

import json
from collections import Counter
from typing import Optional

from domain.policies import TIME_LABEL
from domain.schemas import Answer, AnswerBlock, Citation, PostView


def sample_note(posts: list[PostView], min_posts: int) -> str:
    dates = sorted(p.publish_time[:7] for p in posts if p.publish_time)
    span = f"，{dates[0]} 至 {dates[-1]}" if dates else ""
    note = f"基于 {len(posts)} 篇帖子{span}"
    if len(posts) < min_posts:
        note += "；样本较少，参考性有限"
    return note


def allowed_questions(posts: list[PostView], max_posts: int) -> dict[str, dict]:
    """qid → {text, label}，作为生成与出处校验的唯一原文来源。"""
    out: dict[str, dict] = {}
    for p in posts[:max_posts]:
        for e in p.events:
            for q in e.questions:
                out[q.qid] = {"text": q.text, "hit": q.hit, "is_meta": q.is_meta,
                              "label": f"{e.summary.company}·{e.summary.round}·第{q.original_no or '?'}题"}
    return out


def _profile_text(profiles: list[dict]) -> str:
    return "\n".join(json.dumps(p, ensure_ascii=False) for p in profiles) or "（无）"


def build_user_prompt(query: str, intent: str, user_profile: Optional[str], note: str,
                      posts: list[PostView], profiles: list[dict], max_posts: int,
                      errors: Optional[list[str]] = None) -> str:
    lines = [f"用户问题：{query}", f"intent：{intent}", f"user_profile：{user_profile or '无'}",
             f"sample_note：{note}", "", "## 公司×岗位画像", _profile_text(profiles), "", "## 面经原文题目"]
    for p in posts[:max_posts]:
        lines.append(f"### 帖子 {p.post_id}（{p.publish_time or '时间未知'}）{p.title}")
        for e in p.events:
            lines.append(f"- 事件：{e.summary_text}")
            for q in e.questions:
                if q.is_meta:
                    continue
                mark = "★" if q.hit else ""
                fu = f" (追问自 {q.follow_up_of}，{q.relation})" if q.follow_up_of else ""
                lines.append(f"  - [{q.qid}]{mark} {q.text}{fu}")
    if errors:
        lines += ["", "## 上次输出未通过出处校验，请修正：", *[f"- {e}" for e in errors]]
    lines.append("\n★ 表示与用户问题直接相关的题目。")
    return "\n".join(lines)


def answer(query: str, intent: str, user_profile: Optional[str], posts: list[PostView], profiles: list[dict],
           llm, system_prompt: str, min_posts: int = 3, max_posts: int = 15,
           errors: Optional[list[str]] = None, trace=None) -> Answer:
    note = sample_note(posts, min_posts)
    if llm is None:
        return rule_answer(posts, profiles, note, max_posts)
    user = build_user_prompt(query, intent, user_profile, note, posts, profiles, max_posts, errors)
    r = llm.chat_json(system_prompt, user, Answer, retry=1, temperature=0.3)
    if trace:
        trace.add_tokens(r.prompt_tokens, r.completion_tokens)
    ans = r.parsed
    ans.sample_note = note
    return ans


def rule_answer(posts: list[PostView], profiles: list[dict], note: str, max_posts: int = 15) -> Answer:
    """无 LLM 兜底：所有文字要么来自统计，要么是原文逐字引用。"""
    blocks: list[AnswerBlock] = []
    rounds: Counter = Counter()
    first_q: dict[str, str] = {}
    for p in posts[:max_posts]:
        for e in p.events:
            rounds[e.summary.round] += 1
            for q in e.questions:
                if not q.is_meta:
                    first_q.setdefault(e.event_id, q.qid)
    if rounds:
        desc = "、".join(f"{r} {n} 场" for r, n in rounds.most_common())
        cites = [Citation(qid=q) for q in list(first_q.values())[:3]]
        blocks.append(AnswerBlock(kind="流程", text=f"命中帖子中的面试轮次分布：{desc}。", citations=cites))
    hits = [(q, e) for p in posts[:max_posts] for e in p.events for q in e.questions if q.hit and not q.is_meta][:5]
    if hits:
        text = "与问题最相关的原文题目：" + "；".join(f"「{q.text}」" for q, _ in hits)
        blocks.append(AnswerBlock(kind="高频考点", text=text, citations=[Citation(qid=q.qid, quote=q.text) for q, _ in hits]))
    return Answer(sample_note=note + "（未配置 LLM，以下为规则汇总）", blocks=blocks)
