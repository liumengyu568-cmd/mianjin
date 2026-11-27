"""③ 记忆整理（§6.5）：语义层 = 相似题增量归簇 + 公司×岗位画像。

- 增量归簇：新问题向量与所有簇中心算余弦；最大值 ≥ 阈值则并入并更新中心（滑动平均），否则新建簇；
  代表题取离中心最近的题。is_meta 的题不参与。
- 画像：重算涉及的 (company_id, role_id)：帖子数、通过/未通过数、轮次分布、各轮时长、Top 10 题簇。
"""
from __future__ import annotations

import json
import uuid
from collections import Counter, defaultdict
from datetime import datetime

import numpy as np

from domain.models import Cluster, Event, Profile, Question


def _vec(b: bytes) -> np.ndarray:
    return np.frombuffer(b, dtype=np.float32)


def assign_clusters(questions: list[Question], emb, store, threshold: float = 0.85) -> list[Question]:
    """为问题分配 cluster_id，写回 store。返回更新后的问题列表。"""
    qs = [q for q in questions if not q.is_meta and q.text.strip()]
    if not qs:
        return []
    clusters = store.all_clusters()
    cents = np.stack([_vec(c.centroid) for c in clusters]) if clusters else np.zeros((0, emb.dim), np.float32)
    vecs = emb.encode([q.text for q in qs])
    touched: set[str] = set()
    for q, v in zip(qs, vecs):
        if len(clusters) and cents.shape[1] == v.shape[0]:
            sims = cents @ v
            j = int(np.argmax(sims))
            if sims[j] >= threshold:
                c = clusters[j]
                newc = (cents[j] * c.size + v) / (c.size + 1)
                newc /= (np.linalg.norm(newc) or 1)
                cents[j] = newc
                c.size += 1
                c.centroid = newc.astype(np.float32).tobytes()
                q.cluster_id = c.cluster_id
                touched.add(c.cluster_id)
                continue
        c = Cluster(cluster_id=f"C{uuid.uuid4().hex[:10]}", centroid=v.astype(np.float32).tobytes(),
                    size=1, representative_qid=q.qid, updated_at=datetime.now())
        clusters.append(c)
        cents = np.vstack([cents, v[None, :]]) if len(cents) else v[None, :].copy()
        q.cluster_id = c.cluster_id
        touched.add(c.cluster_id)
    store.update_questions(qs)
    # 代表题：离中心最近
    by_id = {c.cluster_id: (i, c) for i, c in enumerate(clusters)}
    members: dict[str, list[Question]] = defaultdict(list)
    for q in store.get_questions():
        if q.cluster_id in touched:
            members[q.cluster_id].append(q)
    for cid in touched:
        i, c = by_id[cid]
        mem = members.get(cid, [])
        if len(mem) > 1:
            mv = emb.encode([m.text for m in mem])
            c.representative_qid = mem[int(np.argmax(mv @ cents[i]))].qid
        c.updated_at = datetime.now()
        store.save_cluster(c)
    return qs


def compute_profile(company_id: str, role_id: str, events: list[Event], questions: list[Question]) -> Profile:
    """纯函数：根据事件与问题计算画像。"""
    evs = [e for e in events if e.company_id == company_id and e.role_id == role_id]
    post_outcome: dict[str, str] = {}
    for e in evs:
        if e.outcome != "未披露" or e.post_id not in post_outcome:
            post_outcome[e.post_id] = e.outcome
    rounds = Counter(e.round or "未披露" for e in evs)
    durations: dict[str, list[str]] = defaultdict(list)
    for e in evs:
        if e.duration:
            durations[e.round or "未披露"].append(e.duration)
    eids = {e.event_id for e in evs}
    cl = Counter(q.cluster_id for q in questions if q.event_id in eids and q.cluster_id and not q.is_meta)
    return Profile(company_id=company_id, role_id=role_id, n_posts=len(post_outcome),
                   n_offer=sum(1 for o in post_outcome.values() if o == "已offer"),
                   n_fail=sum(1 for o in post_outcome.values() if o == "未通过"),
                   rounds=json.dumps(dict(rounds), ensure_ascii=False),
                   durations=json.dumps(dict(durations), ensure_ascii=False),
                   top_clusters=json.dumps([{"cluster_id": c, "count": n} for c, n in cl.most_common(10)]),
                   updated_at=datetime.now())


def rebuild_profile(company_id: str, role_id: str, store) -> Profile:
    p = compute_profile(company_id, role_id, store.all_events(), store.get_questions())
    store.save_profile(p)
    return p
