"""策略与阈值（纯数据结构）。YAML 读取在 infra/settings.py，这里只定义结构与默认值。"""
from __future__ import annotations

from pydantic import BaseModel


class ScrapePolicy(BaseModel):
    per_run_limit: int = 50
    per_keyword: int = 20
    delay_seconds: tuple[float, float] = (2, 5)      # 两篇之间的额外间隔（阅读停留之外）
    round_limit: int = 15                            # 每轮最多点开
    daily_cap: int = 80                              # 每天最多点开（含抽查）
    active_hours: tuple[int, int] = (9, 23)          # 只在这个时段内跑
    keyword_break: tuple[float, float] = (60, 180)   # 换关键词休息秒数
    captcha_cooldown_hours: float = 6
    read_base_seconds: float = 8                     # 阅读停留基准（再按字数、图片数加）


class PrefilterPolicy(BaseModel):
    enabled: bool = True
    min_conf: float = 0.6
    include_suspect: bool = True       # 「疑似」仅在还有点击预算时点
    saturation_run: int = 8            # 连续 N 张不值得点 → 这个词搜到头
    audit_per_week: int = 4            # 每周从被跳过的卡片里抽查点开几张
    fallback_budget: int = 3           # LLM 不可用时每个词最多点几篇
    examples_k: int = 8
    exclude_words: list[str] = ["招聘", "内推", "急招", "诚招", "求指点", "改简历", "简历修改", "训练营",
                                "课程", "求助", "避雷", "找继任", "招人", "带教"]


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
    prefilter: PrefilterPolicy = PrefilterPolicy()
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
