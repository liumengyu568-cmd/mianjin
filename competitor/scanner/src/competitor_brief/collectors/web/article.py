"""Extract readable text from public article pages."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone

from bs4 import BeautifulSoup
from trafilatura import extract

from competitor_brief.domain.models import ArticleContent
from competitor_brief.infrastructure.network.browser import render_page_html
from competitor_brief.infrastructure.network.http import fetch
from competitor_brief.infrastructure.persistence.content_repository import canonicalize_url


MIN_ARTICLE_CHARS = 200
MAX_ARTICLE_CHARS = 100_000
SENTENCE_END_RE = re.compile(r"[.!?。！？](?:[\"'’”）)]*)")
ACCESS_BARRIER_PHRASES = (
    "access denied",
    "checking your browser",
    "log in to continue",
    "login to continue",
    "sign in to continue",
    "subscribe to continue reading",
    "verify you are human",
)
ACCESS_BARRIER_TITLES = (
    "access denied",
    "just a moment",
    "log in",
    "login",
    "sign in",
    "verify you are human",
)


def _clean_paragraphs(text: str) -> str:
    paragraphs: list[str] = []
    previous = ""
    for raw in re.split(r"\n\s*\n|\n", text or ""):
        paragraph = " ".join(raw.split()).strip()
        if not paragraph or paragraph == previous:
            continue
        paragraphs.append(paragraph)
        previous = paragraph
    return "\n\n".join(paragraphs)


def _selector_text(soup: BeautifulSoup, selector: str) -> str:
    node = soup.select_one(selector)
    if node is None:
        return ""
    for unwanted in node.select("script, style, nav, footer, header, aside, form"):
        unwanted.decompose()
    paragraphs = [element.get_text(" ", strip=True) for element in node.select("h1, h2, p, li")]
    return _clean_paragraphs("\n\n".join(paragraphs) or node.get_text("\n", strip=True))


def extract_article_text(html: str) -> tuple[str, str]:
    extracted = _clean_paragraphs(
        extract(
            html,
            output_format="txt",
            include_comments=False,
            include_tables=False,
            favor_precision=True,
        )
        or ""
    )
    if len(extracted) >= MIN_ARTICLE_CHARS:
        return extracted, "trafilatura"

    soup = BeautifulSoup(html, "html.parser")
    for selector, method in (("article", "article"), ("main", "main"), ('[role="main"]', "role-main")):
        candidate = _selector_text(soup, selector)
        if len(candidate) >= MIN_ARTICLE_CHARS:
            return candidate, method
    return "", "none"


def _has_access_barrier(html: str) -> bool:
    soup = BeautifulSoup(html, "html.parser")
    title = " ".join((soup.title.get_text(" ", strip=True) if soup.title else "").split()).casefold()
    visible = " ".join(soup.get_text(" ", strip=True).split()).casefold()[:2_000]
    if any(marker in title for marker in ACCESS_BARRIER_TITLES):
        return True
    if any(marker in visible for marker in ACCESS_BARRIER_PHRASES):
        return True
    password_field = soup.select_one('input[type="password"]')
    return password_field is not None and any(
        marker in visible[:500] for marker in ("log in", "login", "sign in")
    )


def _truncate_at_sentence(text: str, limit: int) -> tuple[str, bool]:
    text = text.strip()
    if len(text) <= limit:
        return text, False
    window = text[:limit]
    boundaries = [match.end() for match in SENTENCE_END_RE.finditer(window)]
    end = boundaries[-1] if boundaries else limit
    return window[:end].rstrip(), True


def build_summary(text: str, max_chars: int) -> str:
    if max_chars <= 0:
        return ""
    paragraphs = [part.strip() for part in text.split("\n\n") if part.strip()]
    candidate = " ".join(paragraphs)
    if len(candidate) <= max_chars:
        return candidate
    boundaries = [match.end() for match in SENTENCE_END_RE.finditer(candidate[:max_chars])]
    if boundaries:
        return candidate[: boundaries[-1]].strip()
    return candidate[:max_chars].rstrip()


def fetch_article(url: str, *, render_fallback: bool = True) -> ArticleContent:
    canonical = canonicalize_url(url)
    fetched_at = datetime.now(timezone.utc).isoformat()
    record = ArticleContent(url=url, canonical_url=canonical, fetched_at=fetched_at)
    try:
        response = fetch(url)
        html = response.content.decode("utf-8", errors="replace")
        if _has_access_barrier(html):
            record.extraction_status = "failed"
            record.error = "页面存在登录、订阅或机器人验证等访问限制"
            return record
        text, method = extract_article_text(html)
        if not text and render_fallback:
            rendered_html = render_page_html(url)
            if not _has_access_barrier(rendered_html):
                text, method = extract_article_text(rendered_html)
                if text:
                    method = f"rendered-{method}"
        if not text:
            record.extraction_status = "failed"
            record.error = "未能从页面提取有效正文"
            return record

        text, truncated = _truncate_at_sentence(text, MAX_ARTICLE_CHARS)
        record.original_text = text
        record.original_summary = build_summary(text, 500)
        record.source_language = "zh" if re.search(r"[\u3400-\u9fff]", text) else "en"
        record.extraction_status = "partial" if truncated else "success"
        record.extraction_method = method
        record.content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return record
    except Exception as exc:
        record.extraction_status = "failed"
        record.error = str(exc).splitlines()[0][:300]
        return record
