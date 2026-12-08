"""数据库表定义（SQLModel = 表结构 + Pydantic 校验）。见技术方案 §3.1。

注意：本文件只定义结构，不做任何 IO。连接与读写在 infra/db.py。
"""
from __future__ import annotations

from pydantic import NaiveDatetime
from typing import Optional

from sqlmodel import Field, SQLModel


class PostStatus:
    """帖子处理状态机（§3.3）。每个阶段只处理上一状态的帖子。"""
    SCRAPED = "scraped"
    OCR_DONE = "ocr_done"
    CANONICAL = "canonical"
    CHUNKED = "chunked"
    VALIDATED = "validated"
    CONSOLIDATED = "consolidated"
    INDEXED = "indexed"
    ARCHIVED = "archived"   # 非面试记录 / 重复转载
    REVIEW = "review"       # 校验失败进人工队列
    ERROR = "error"

    ORDER = [SCRAPED, OCR_DONE, CANONICAL, CHUNKED, VALIDATED, CONSOLIDATED, INDEXED]


# ── ② Memory：原始数据 ─────────────────────────────────────────

class Post(SQLModel, table=True):
    __tablename__ = "posts"
    post_id: str = Field(primary_key=True)
    url: str = ""
    title: str = ""
    body: str = ""
    tags: str = "[]"                    # JSON 数组
    author_id: str = ""
    publish_time: Optional[NaiveDatetime] = None
    crawl_time: Optional[NaiveDatetime] = None
    like_count: int = 0
    collect_count: int = 0
    comment_count: int = 0
    simhash: str = ""
    status: str = PostStatus.SCRAPED
    pipeline_version: str = ""
    error: str = ""
    keyword: str = ""                   # 抓取时使用的关键词（便于追溯）


class Image(SQLModel, table=True):
    __tablename__ = "images"
    post_id: str = Field(primary_key=True)
    idx: int = Field(primary_key=True)
    path: str = ""
    url: str = ""
    width: int = 0
    height: int = 0
    skipped: bool = False               # 头像/图标等被 OCR 过滤


class OcrLine(SQLModel, table=True):
    __tablename__ = "ocr_lines"
    post_id: str = Field(primary_key=True)
    img_idx: int = Field(primary_key=True)
    line_no: int = Field(primary_key=True)
    text: str = ""
    x0: float = 0
    y0: float = 0
    x1: float = 0
    y1: float = 0
    conf: float = 0


class CanonicalDocRow(SQLModel, table=True):
    __tablename__ = "canonical_docs"
    post_id: str = Field(primary_key=True)
    text: str = ""                      # 规范原文，生成后只读
    line_map: str = "[]"                # JSON：每一行 → 来源
    text_hash: str = ""


# ── ③ Memory Core：情景层 ─────────────────────────────────────

class Event(SQLModel, table=True):
    __tablename__ = "events"
    event_id: str = Field(primary_key=True)   # {post_id}-E{n}
    post_id: str = Field(index=True)
    seq: int = 0
    company_raw: Optional[str] = None
    company_id: Optional[str] = Field(default=None, index=True)
    role_raw: Optional[str] = None
    role_id: Optional[str] = Field(default=None, index=True)
    level: str = "未披露"
    round: Optional[str] = None
    duration: Optional[str] = None
    outcome: str = "未披露"
    outcome_src: str = "未披露"
    background_text: Optional[str] = None
    background_src: str = "未披露"
    line_start: int = 0
    line_end: int = 0


class Question(SQLModel, table=True):
    __tablename__ = "questions"
    qid: str = Field(primary_key=True)        # {event_id}-Q{n}
    event_id: str = Field(index=True)
    post_id: str = Field(index=True)
    seq: int = 0
    original_no: Optional[str] = None
    text: str = ""                            # 程序截取的逐字原文
    line_start: int = 0
    line_end: int = 0
    note_text: Optional[str] = None
    follow_up_of: Optional[str] = None
    relation: str = "无"
    is_meta: bool = False
    cluster_id: Optional[str] = Field(default=None, index=True)


# ── ③ Memory Core：归一层与语义层 ─────────────────────────────

class Cluster(SQLModel, table=True):
    __tablename__ = "clusters"
    cluster_id: str = Field(primary_key=True)
    centroid: bytes = b""
    size: int = 0
    representative_qid: str = ""
    updated_at: Optional[NaiveDatetime] = None


class Profile(SQLModel, table=True):
    __tablename__ = "profiles"
    company_id: str = Field(primary_key=True)
    role_id: str = Field(primary_key=True)
    n_posts: int = 0
    n_offer: int = 0
    n_fail: int = 0
    rounds: str = "{}"
    durations: str = "{}"
    top_clusters: str = "[]"
    updated_at: Optional[NaiveDatetime] = None


class ChunkCache(SQLModel, table=True):
    """LLM 切块结果离线缓存（PRD §8.3-5）：按 pipeline 版本缓存，prompt 升级时整批重跑。"""
    __tablename__ = "chunk_cache"
    post_id: str = Field(primary_key=True)
    pipeline_version: str = Field(primary_key=True)
    result_json: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    created_at: Optional[NaiveDatetime] = None


class KeywordRun(SQLModel, table=True):
    """每个搜索关键词的抓取记录：用于测试控制台区分「已抓取 / 未抓取」关键词。"""
    __tablename__ = "keyword_runs"
    keyword: str = Field(primary_key=True)
    runs: int = 0
    found: int = 0                      # 最近一次搜到的条数
    new: int = 0                        # 累计新入库篇数
    last_run: Optional[NaiveDatetime] = None


class ScrapeTask(SQLModel, table=True):
    """抓取队列中的一个任务（一个关键词）。
    status: queued 排队 / running 进行中 / done 完成 / failed 失败 / cancelled 已取消"""
    __tablename__ = "scrape_tasks"
    id: Optional[int] = Field(default=None, primary_key=True)
    keyword: str = Field(index=True)
    status: str = Field(default="queued", index=True)
    found: int = 0
    new: int = 0
    rounds: int = 0                     # 被执行了几轮（因篇数上限中断会在下一轮继续）
    note: str = ""
    company_id: Optional[str] = Field(default=None, index=True)   # 为「添加关注公司」烤制时填写
    priority: int = 0                   # 越大越先执行；关注公司的烤制任务为 10
    created_at: Optional[NaiveDatetime] = None
    started_at: Optional[NaiveDatetime] = None
    finished_at: Optional[NaiveDatetime] = None


class Company(SQLModel, table=True):
    """用户添加的关注公司（内置公司仍来自 config/aliases.yaml 与前端配置）。"""
    __tablename__ = "companies"
    id: str = Field(primary_key=True)    # u-xxxxxx
    name: str
    aliases: str = "[]"                  # JSON 数组，均为原文写法
    source: str = "user"
    art: str = "{}"                      # JSON：{"image", "artCrops", "artSize"}；空 = 前端用小面包机兜底
    target: int = 5                      # 目标篇数
    removed: bool = False
    note: str = ""                       # 识别说明（如 DeepSeek 的判断）
    created_at: Optional[NaiveDatetime] = None
    last_bake_date: Optional[str] = None  # 最近一次（补）烤入队的日期 YYYY-MM-DD


class Note(SQLModel, table=True):
    """烘焙笔记本里的一条笔记：一段划线的帖子原文 + 可选的想法。
    定位：帖子 + 段落（block，如 questions:3）+ 段内起止位置；另存原文和前后文，前端改版后可重新找回。"""
    __tablename__ = "notes"
    id: Optional[int] = Field(default=None, primary_key=True)
    post_id: str = Field(index=True)
    company_id: str = Field(default="", index=True)
    block: str = ""                      # questions:3 / reflection:0 / followups:1
    qid: Optional[str] = None            # 划在题目上时对应的题目 ID
    start: int = 0
    end: int = 0
    quote: str = ""                      # 划中的原文（逐字）
    prefix: str = ""                     # 前文（最多 20 字）
    suffix: str = ""                     # 后文（最多 20 字）
    note: str = ""                       # 我的想法，可为空
    created_at: Optional[NaiveDatetime] = None
    updated_at: Optional[NaiveDatetime] = None


class CardDecision(SQLModel, table=True):
    """预筛对每张搜索卡片的决策；最终是否是面经由 posts.status 回流得到。"""
    __tablename__ = "card_decisions"
    id: Optional[int] = Field(default=None, primary_key=True)
    post_id: str = Field(index=True)
    keyword: str = Field(index=True)
    title: str = ""
    rank: int = 0
    likes: int = 0
    label: str = ""                     # 面经 / 疑似 / 非面经
    confidence: float = 0
    source: str = ""                    # rule / llm / fallback
    reason: str = ""
    planned: bool = False               # 进入点击清单
    audit: bool = False                 # 漏检抽查
    clicked: bool = False               # 实际点开并入库
    created_at: Optional[NaiveDatetime] = Field(default=None, index=True)


class AppSetting(SQLModel, table=True):
    __tablename__ = "app_settings"
    key: str = Field(primary_key=True)
    value: str = "{}"                   # JSON


class ReviewItem(SQLModel, table=True):
    __tablename__ = "review_queue"
    id: Optional[int] = Field(default=None, primary_key=True)
    post_id: str = Field(index=True)
    reason: str = ""
    payload: str = ""
    created_at: Optional[NaiveDatetime] = None


class AskRecord(SQLModel, table=True):
    """一次问答的持久记录，与用户想法分开存储。"""
    __tablename__ = "ask_records"
    id: str = Field(primary_key=True)
    query: str
    note_id: Optional[int] = Field(default=None, index=True)
    context: str = "{}"
    scope: str = "all"
    time_range: str = "all"
    status: str = "pending"
    step: str = "等待检索"
    result: str = "{}"
    error: str = ""
    created_at: Optional[NaiveDatetime] = None
