"""Pure URL, date, state-window, and content-fingerprint helpers."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from dateutil import parser as date_parser


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def canonical_url(value: str, base_url: str) -> str:
    if not value:
        return ""
    try:
        parsed = urlparse(urljoin(base_url, value))
    except ValueError:
        return ""
    if parsed.scheme not in {"http", "https"}:
        return ""
    query = []
    for part in parsed.query.split("&") if parsed.query else []:
        key = part.split("=", 1)[0].lower()
        if not key.startswith("utm_") and key not in {"ref", "source", "campaign"}:
            query.append(part)
    return parsed._replace(fragment="", query="&".join(query)).geturl().rstrip("/")


def parse_date(
    value: str, default_now: datetime | None = None
) -> tuple[datetime | None, bool]:
    text = (value or "").strip()
    if not text:
        return None, False
    date_only = not bool(re.search(r"\d{1,2}:\d{2}|T\d{1,2}", text))
    try:
        parsed = parsedate_to_datetime(text)
    except (TypeError, ValueError, OverflowError):
        try:
            default = aware(default_now or utc_now()).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            parsed = date_parser.parse(text, fuzzy=True, default=default)
        except (TypeError, ValueError, OverflowError):
            return None, date_only
    return aware(parsed), date_only


def date_is_in_window(
    published_at: datetime,
    date_only: bool,
    window_start: datetime,
    window_end: datetime,
) -> bool:
    published_at = aware(published_at)
    if date_only:
        day_start = published_at.replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + timedelta(days=1)
        return day_end >= window_start and day_start <= window_end
    return window_start <= published_at <= window_end


def content_fingerprint(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for element in soup.select("script, style, nav, footer, form, noscript"):
        element.decompose()
    body = soup.find("article") or soup.find("main") or soup.body or soup
    normalized = " ".join(body.get_text(" ", strip=True).split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def recent_state(
    source_state: dict | None,
    hours: int,
    now: datetime,
) -> bool:
    if not source_state or not source_state.get("last_checked_at"):
        return False
    try:
        previous = aware(datetime.fromisoformat(source_state["last_checked_at"]))
    except (TypeError, ValueError):
        return False
    return timedelta(0) <= now - previous <= timedelta(hours=hours)
