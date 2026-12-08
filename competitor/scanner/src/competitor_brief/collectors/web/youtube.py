"""YouTube feed, page, and browser fallback collector."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from typing import Any, Iterable

from competitor_brief.collectors.web.common import (
    canonical_url,
    date_is_in_window,
    recent_state,
)
from competitor_brief.collectors.web.rss import extract_feed_items
from competitor_brief.domain.models import ScanResult, UpdateItem
from competitor_brief.infrastructure.network.browser import collect_youtube_videos
from competitor_brief.infrastructure.network.http import fetch


def _youtube_initial_data(html: str) -> dict[str, Any]:
    decoder = json.JSONDecoder()
    for marker in ("var ytInitialData = ", 'window["ytInitialData"] = '):
        position = html.find(marker)
        if position < 0:
            continue
        try:
            value, _ = decoder.raw_decode(html[position + len(marker) :].lstrip())
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return {}


def _walk_json(value: Any) -> Iterable[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_json(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_json(child)


def _simple_text(value: Any) -> str:
    if not isinstance(value, dict):
        return ""
    if value.get("simpleText"):
        return str(value["simpleText"])
    return "".join(
        str(run.get("text", ""))
        for run in value.get("runs", [])
        if isinstance(run, dict)
    )


def parse_relative_time(value: str, now: datetime) -> tuple[datetime | None, bool]:
    text = " ".join((value or "").strip().split())
    match = re.search(
        r"(\d+)\s+(second|minute|hour|day|week|month|year)s?\s+ago",
        text,
        re.IGNORECASE,
    )
    units = {
        "second": lambda amount: timedelta(seconds=amount),
        "minute": lambda amount: timedelta(minutes=amount),
        "hour": lambda amount: timedelta(hours=amount),
        "day": lambda amount: timedelta(days=amount),
        "week": lambda amount: timedelta(weeks=amount),
        "month": lambda amount: timedelta(days=30 * amount),
        "year": lambda amount: timedelta(days=365 * amount),
    }
    if match:
        unit = match.group(2).lower()
        return now - units[unit](int(match.group(1))), unit in {
            "day",
            "week",
            "month",
            "year",
        }
    match = re.search(r"(\d+)\s*(秒|分钟|小时|天|周|个月|年)前", text)
    chinese_units = {
        "秒": lambda amount: timedelta(seconds=amount),
        "分钟": lambda amount: timedelta(minutes=amount),
        "小时": lambda amount: timedelta(hours=amount),
        "天": lambda amount: timedelta(days=amount),
        "周": lambda amount: timedelta(weeks=amount),
        "个月": lambda amount: timedelta(days=30 * amount),
        "年": lambda amount: timedelta(days=365 * amount),
    }
    if match:
        unit = match.group(2)
        return now - chinese_units[unit](int(match.group(1))), unit in {
            "天",
            "周",
            "个月",
            "年",
        }
    return None, False


def extract_youtube_items(
    source: dict[str, Any], html: str, now: datetime
) -> list[tuple[UpdateItem, datetime | None, bool]]:
    data = _youtube_initial_data(html)
    items: dict[str, tuple[UpdateItem, datetime | None, bool]] = {}
    for node in _walk_json(data):
        renderer = node.get("videoRenderer") or node.get("gridVideoRenderer")
        if not isinstance(renderer, dict):
            continue
        video_id = str(renderer.get("videoId", ""))
        if not video_id:
            continue
        title = _simple_text(renderer.get("title")) or "未命名视频"
        evidence = _simple_text(renderer.get("publishedTimeText"))
        published_at, date_only = parse_relative_time(evidence, now)
        url = f"https://www.youtube.com/watch?v={video_id}"
        item = UpdateItem(
            title,
            url,
            published_at.isoformat() if published_at else None,
            evidence,
        )
        items.setdefault(url, (item, published_at, date_only))
    return list(items.values())


def scan_youtube_source(source, source_state, now, hours, baseline):
    errors: list[str] = []
    items: list[tuple[UpdateItem, datetime | None, bool]] = []
    try:
        response = fetch(source["feed_url"])
        items = extract_feed_items(source, response.content)
    except Exception as exc:
        errors.append(f"频道Feed失败：{exc}")
    if not items:
        try:
            response = fetch(source["url"])
            items = extract_youtube_items(source, response.text, now)
        except Exception as exc:
            errors.append(f"频道页面失败：{exc}")
    if not items:
        try:
            cards = collect_youtube_videos(source["url"])
            for card in cards:
                published_at, date_only = parse_relative_time(card["time"], now)
                item = UpdateItem(
                    card["title"],
                    canonical_url(card["url"], source["url"]),
                    published_at.isoformat() if published_at else None,
                    card["time"],
                )
                items.append((item, published_at, date_only))
        except Exception as exc:
            errors.append(f"浏览器读取频道失败：{exc}")
    if not items:
        raise ValueError("；".join(errors) or "频道中没有找到公开视频")

    start = now - timedelta(hours=hours)
    updates = [] if baseline else [
        item
        for item, published, date_only in items
        if published and date_is_in_window(published, date_only, start, now)
    ]
    known_links = {item.url: item.title for item, _, _ in items}
    can_compare = recent_state(source_state, hours, now)
    previous_links = set((source_state or {}).get("known_links", {}))
    if not baseline and can_compare:
        for url in sorted(set(known_links) - previous_links):
            if all(item.url != url for item in updates):
                updates.append(
                    UpdateItem(
                        known_links[url],
                        url,
                        now.isoformat(),
                        "最近一次扫描后首次发现",
                    )
                )
    if baseline:
        status = "否"
    elif updates:
        status = "是"
    elif any(published for _, published, _ in items) or can_compare:
        status = "否"
    else:
        status = "未能确认"
    result = ScanResult(source["id"], source["name"], source["url"], status, updates)
    next_state = {"last_checked_at": now.isoformat(), "known_links": known_links}
    return result, next_state
