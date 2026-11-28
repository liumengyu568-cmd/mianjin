"""策略与阈值（纯数据结构）。YAML 读取在 infra/settings.py，这里只定义结构与默认值。"""
from __future__ import annotations

from pydantic import BaseModel


class ScrapePolicy(BaseModel):
    per_run_limit: int = 50
    per_keyword: int = 20
    delay_seconds: tuple[float, float] = (2, 5)


class OcrPolicy(BaseModel):
    min_width: int = 200
    min_height: int = 200
    min_kb: int = 10


class DedupPolicy(BaseModel):
    simhash_distance: int = 3


class ChunkPolicy(BaseModel):
    max_lines_per_call: int = 200
    retry: int = 1
    min_coverage: float = 0.7


class ClusterPolicy(BaseModel):
    sim_threshold: float = 0.85


class RetrievePolicy(BaseModel):
    k: int = 50
    rerank_top: int = 20
    rrf_k: int = 60
    min_vector_sim: float = 0.5
    min_rerank_score: float = 0.05


class JudgePolicy(BaseModel):
    min_posts: int = 3
    too_broad_posts: int = 30


class RelaxPolicy(BaseModel):
    max_rounds: int = 2
    ladder: list[str] = ["role_synonyms", "drop_level", "widen_time"]


class AnswerPolicy(BaseModel):
    max_posts_in_context: int = 15
    retry: int = 1


class Policies(BaseModel):
    pipeline_version: str = "chunk-v1"
    scrape: ScrapePolicy = ScrapePolicy()
    ocr: OcrPolicy = OcrPolicy()
    dedup: DedupPolicy = DedupPolicy()
    chunk: ChunkPolicy = ChunkPolicy()
    cluster: ClusterPolicy = ClusterPolicy()
    retrieve: RetrievePolicy = RetrievePolicy()
    judge: JudgePolicy = JudgePolicy()
    relax: RelaxPolicy = RelaxPolicy()
    answer: AnswerPolicy = AnswerPolicy()
    prechunk_patterns: dict[str, str] = {}

    @property
    def max_relax(self) -> int:
        return self.relax.max_rounds


TIME_LADDER = ["3m", "6m", "1y", "all"]
TIME_DAYS = {"3m": 92, "6m": 183, "1y": 366, "all": None}
TIME_LABEL = {"3m": "近 3 个月", "6m": "近半年", "1y": "近 1 年", "all": "不限时间"}
