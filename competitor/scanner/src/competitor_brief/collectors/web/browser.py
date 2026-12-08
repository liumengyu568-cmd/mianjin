"""Business rules for JavaScript-rendered article-list sources."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from bs4 import BeautifulSoup

from competitor_brief.collectors.web.common import date_is_in_window, parse_date, recent_state
from competitor_brief.domain.models import ScanResult, UpdateItem
from competitor_brief.infrastructure.network.browser import collect_rendered_links
from competitor_brief.infrastructure.network.http import fetch


def scan_browser_list_source(source, source_state, now, hours, baseline):
    links = collect_rendered_links(
        source["url"],
        str(source["path_contains"]),
        int(source.get("render_wait_ms", 6_000)),
        int(source.get("max_links", 20)),
    )
    if not links:
        raise ValueError("动态页面中没有找到公告链接")

    def fetch_timed_item(
        pair: tuple[str, str],
    ) -> tuple[UpdateItem, datetime, bool] | None:
        url, fallback_title = pair
        try:
            soup = BeautifulSoup(fetch(url).content, "html.parser")
        except Exception:
            return None
        time_meta = soup.select_one("meta[property='article:published_time']")
        raw_date = str(time_meta.get("content", "")) if time_meta else ""
        published_at, date_only = parse_date(raw_date, now)
        if not published_at:
            return None
        title_meta = soup.select_one("meta[property='og:title']")
        title = (
            str(title_meta.get("content", "")).strip()
            if title_meta
            else fallback_title
        )
        return (
            UpdateItem(title or fallback_title, url, published_at.isoformat(), raw_date),
            published_at,
            date_only,
        )

    with ThreadPoolExecutor(max_workers=min(6, len(links))) as executor:
        timed = [item for item in executor.map(fetch_timed_item, links.items()) if item]

    start = now - timedelta(hours=hours)
    timed_updates = [] if baseline else [
        item
        for item, published, date_only in timed
        if date_is_in_window(published, date_only, start, now)
    ]
    can_compare = recent_state(source_state, hours, now)
    previous_links = set((source_state or {}).get("known_links", {}))
    discovered = [] if baseline or not can_compare else [
        UpdateItem(links[url], url, now.isoformat(), "最近一次扫描后首次发现")
        for url in sorted(set(links) - previous_links)
    ]
    combined = {item.url: item for item in [*timed_updates, *discovered]}
    updates = list(combined.values())
    if baseline:
        status = "否"
    elif updates:
        status = "是"
    elif timed or can_compare:
        status = "否"
    else:
        status = "未能确认"
    result = ScanResult(source["id"], source["name"], source["url"], status, updates)
    next_state = {"last_checked_at": now.isoformat(), "known_links": links}
    return result, next_state
