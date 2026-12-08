"""RSS and Atom extraction and source scanning."""

from __future__ import annotations

import calendar
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import feedparser

from competitor_brief.collectors.web.common import canonical_url, date_is_in_window, parse_date
from competitor_brief.domain.models import ScanResult, UpdateItem
from competitor_brief.infrastructure.network.http import fetch


def _feed_datetime(entry: Any) -> tuple[datetime | None, bool, str]:
    for field in ("published_parsed", "updated_parsed", "created_parsed"):
        value = getattr(entry, field, None)
        if value:
            return datetime.fromtimestamp(calendar.timegm(value), tz=timezone.utc), False, field
    for field in ("published", "updated", "created"):
        value = getattr(entry, field, None)
        if value:
            parsed, date_only = parse_date(str(value))
            return parsed, date_only, str(value)
    return None, False, ""


def extract_feed_items(
    source: dict[str, Any], content: bytes | str
) -> list[tuple[UpdateItem, datetime | None, bool]]:
    feed = feedparser.parse(content)
    items: list[tuple[UpdateItem, datetime | None, bool]] = []
    for entry in feed.entries:
        url = canonical_url(str(getattr(entry, "link", "")), source["url"])
        if not url:
            continue
        published_at, date_only, evidence = _feed_datetime(entry)
        item = UpdateItem(
            title=str(getattr(entry, "title", "未命名更新")).strip() or "未命名更新",
            url=url,
            published_at=published_at.isoformat() if published_at else None,
            time_evidence=evidence,
        )
        title_pattern = source.get("include_title_regex")
        url_pattern = source.get("include_url_regex")
        if title_pattern and not re.search(str(title_pattern), item.title, re.IGNORECASE):
            continue
        if url_pattern and not re.search(str(url_pattern), item.url, re.IGNORECASE):
            continue
        items.append((item, published_at, date_only))
    return items


def scan_rss_source(source, source_state, now, hours, baseline):
    response = fetch(source["feed_url"])
    items = extract_feed_items(source, response.content)
    if not items:
        unfiltered_source = dict(source)
        unfiltered_source.pop("include_title_regex", None)
        unfiltered_source.pop("include_url_regex", None)
        if not extract_feed_items(unfiltered_source, response.content):
            raise ValueError("Feed中没有找到文章")
    start = now - timedelta(hours=hours)
    updates = [] if baseline else [
        item
        for item, published, date_only in items
        if published and date_is_in_window(published, date_only, start, now)
    ]
    result = ScanResult(
        source["id"], source["name"], source["url"], "是" if updates else "否", updates
    )
    next_state = {
        "last_checked_at": now.isoformat(),
        "known_links": {item.url: item.title for item, _, _ in items},
    }
    return result, next_state
