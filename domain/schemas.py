"""跨层数据结构（Pydantic）。见技术方案 §3.4 及 §4、§8。"""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

SrcLiteral = Literal["标题", "正文", "标签", "未披露"]


# ── ① 抓取 ─────────────────────────────────────────────────────

class SearchHit(BaseModel):
    post_id: str
    url: str
    title: str = ""
    author_name: str = ""
    keyword: str = ""
    xsec_token: str = ""
    likes: int = 0
    note_type: str = ""          # normal（图文）/ video
    rank: int = 0                # 在搜索结果中的位置


class RawPost(BaseModel):
    post_id: str
    url: str
    title: str = ""
    body: str = ""
    tags: list[str] = []
    author_id: str = ""
    publish_time: Optional[datetime] = None
    like_count: int = 0
    collect_count: int = 0
    comment_count: int = 0
    image_urls: list[str] = []
    keyword: str = ""


class ImageFile(BaseModel):
    idx: int
    path: str
    url: str = ""
    width: int = 0
    height: int = 0


class OcrLineData(BaseModel):
    text: str
    x0: float = 0
    y0: float = 0
    x1: float = 0
    y1: float = 0
    conf: float = 1.0
    img_idx: int = 0
    line_no: int = 0


# ── ② Memory：规范原文 ────────────────────────────────────────

class LineRef(BaseModel):
    """规范原文某一行的出处。"""
    line: int
    src: Literal["title", "body", "ocr"]
    char_start: Optional[int] = None    # body：在 post.body 中的字符区间 [start, end)
    char_end: Optional[int] = None
    img_idx: Optional[int] = None       # ocr
    line_no: Optional[int] = None


class CanonicalDoc(BaseModel):
    post_id: str
    lines: list[str]
    line_map: list[LineRef]
    text_hash: str = ""
    tags: list[str] = []

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


# ── ③ Memory Core：切块 ────────────────────────────────────────

class Hint(BaseModel):
    line: int
    type: str
    value: str


class LineSpan(BaseModel):
    start: int
    end: int            # 闭区间，行号


class ChunkQuestion(BaseModel):
    lines: LineSpan
    original_no: Optional[str] = None
    note_lines: Optional[LineSpan] = None
    follow_up_of: Optional[int] = None      # 同一事件内题目序号（0 起）；-1 = 简历项目
    relation: Literal["原文明确", "系统分析", "无"] = "无"
    is_meta: bool = False


class ChunkEvent(BaseModel):
    lines: LineSpan
    company: Optional[str] = None
    role: Optional[str] = None
    level: Optional[str] = None
    round: Optional[str] = None
    duration: Optional[str] = None
    outcome: Optional[str] = None
    outcome_from: SrcLiteral = "未披露"
    background: Optional[str] = None        # 原文写法（须为 background_lines 的子串）；为空则取整行
    background_lines: Optional[LineSpan] = None
    background_from: SrcLiteral = "未披露"
    questions: list[ChunkQuestion] = []


class ChunkResult(BaseModel):
    doc_type: Literal["面试记录", "题库合集", "其他"]
    events: list[ChunkEvent] = []


class ValidationIssue(BaseModel):
    code: str
    message: str
    event: Optional[int] = None
    question: Optional[int] = None


# ── ④ Agentic RAG ─────────────────────────────────────────────

class Conditions(BaseModel):
    company_ids: list[str] = []
    company_raw: list[str] = []
    role_ids: list[str] = []
    level: Optional[str] = None
    topic: Optional[str] = None
    intent: Literal["检索型", "推理型"] = "检索型"
    user_profile: Optional[str] = None


class QuestionHit(BaseModel):
    qid: str
    post_id: str
    event_id: str
    score: float = 0.0
    text: str = ""


class Citation(BaseModel):
    qid: str
    quote: Optional[str] = None     # 必须是原文子串


class AnswerBlock(BaseModel):
    kind: Literal["流程", "高频考点", "追问链", "对比", "面经原文", "AI分析"]
    text: str
    citations: list[Citation] = []


class Answer(BaseModel):
    sample_note: str = ""
    blocks: list[AnswerBlock] = []
    refine_suggestions: list[str] = []


# ── API 视图 ──────────────────────────────────────────────────

class QuestionView(BaseModel):
    qid: str
    original_no: Optional[str] = None
    text: str
    note_text: Optional[str] = None
    relation: str = "无"
    follow_up_of: Optional[str] = None
    is_meta: bool = False
    hit: bool = False
    source: dict = Field(default_factory=dict)


class EventSummary(BaseModel):
    company: str = "未披露"
    role: str = "未披露"
    level: str = "未披露"
    round: str = "未披露"
    duration: str = "未披露"
    outcome: str = "未披露"
    outcome_src: str = "未披露"
    background: str = "未披露"
    background_src: str = "未披露"


class EventView(BaseModel):
    event_id: str
    summary: EventSummary
    summary_text: str = ""
    questions: list[QuestionView] = []


class PostView(BaseModel):
    post_id: str
    url: str = ""
    title: str = ""
    publish_time: Optional[str] = None
    n_hits: int = 0
    completeness: int = 0
    events: list[EventView] = []
