"""Static HTML list, article metadata, and fixed-page collectors."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from typing import Any, Iterable
from urllib.parse import urlparse

from bs4 import BeautifulSoup, Tag

from competitor_brief.collectors.web.common import (
    aware,
    canonical_url,
    content_fingerprint,
    date_is_in_window,
    parse_date,
    recent_state,
    utc_now,
)
from competitor_brief.domain.models import ScanResult, UpdateItem
from competitor_brief.infrastructure.network.http import fetch


DATE_PATTERNS = [
    re.compile(r"\b20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}\b"),
    re.compile(r"20\d{2}年\d{1,2}月\d{1,2}日"),
    re.compile(
        r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
        r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|"
        r"Dec(?:ember)?)\s+\d{1,2},?(?:\s+20\d{2})?\b",
        re.IGNORECASE,
    ),
]


def _json_ld_nodes(value: Any) -> Iterable[dict[str, Any]]:
    if isinstance(value, list):
        for item in value:
            yield from _json_ld_nodes(item)
        return
    if not isinstance(value, dict):
        return
    yield value
    yield from _json_ld_nodes(value.get("@graph", []))


def _html_url_is_allowed(source: dict[str, Any], url: str) -> bool:
    parsed = urlparse(url)
    source_host = urlparse(source["url"]).netloc
    if source.get("same_host_only", True) and parsed.netloc != source_host:
        return False
    pattern = source.get("link_path_regex")
    return not pattern or bool(re.search(str(pattern), parsed.path))


def _container_title(container: Tag, link: Tag | None = None) -> str:
    heading = container.find(["h1", "h2", "h3", "h4"])
    value = heading.get_text(" ", strip=True) if heading else ""
    if not value and link:
        value = link.get_text(" ", strip=True)
    return value or container.get_text(" ", strip=True)[:180] or "未命名更新"


def _configured_html_items(
    source: dict[str, Any], soup: BeautifulSoup, default_now: datetime
) -> list[tuple[UpdateItem, datetime, bool]]:
    item_selector = source.get("item_selector")
    date_selector = source.get("date_selector")
    if not item_selector or not date_selector:
        return []
    items: list[tuple[UpdateItem, datetime, bool]] = []
    for container in soup.select(str(item_selector)):
        date_element = container.select_one(str(date_selector))
        if not date_element:
            continue
        raw_date = str(
            date_element.get("datetime") or date_element.get_text(" ", strip=True)
        )
        published_at, date_only = parse_date(raw_date, default_now)
        if not published_at:
            continue
        title_element = container.select_one(
            str(source.get("title_selector", "h1,h2,h3,h4"))
        )
        title = (
            title_element.get_text(" ", strip=True)
            if title_element
            else _container_title(container)
        )
        link_element = container.select_one(str(source.get("link_selector", "a[href]")))
        url = canonical_url(
            str(link_element.get("href")) if link_element else source["url"],
            source["url"],
        )
        if url and _html_url_is_allowed(source, url):
            items.append(
                (
                    UpdateItem(title, url, published_at.isoformat(), raw_date),
                    published_at,
                    date_only,
                )
            )
    return items


def extract_html_timed_items(
    source: dict[str, Any], html: str, default_now: datetime | None = None
) -> list[tuple[UpdateItem, datetime, bool]]:
    now = aware(default_now or utc_now())
    soup = BeautifulSoup(html, "html.parser")
    items = _configured_html_items(source, soup, now)
    if source.get("use_generic_timed_items", True):
        for script in soup.select("script[type='application/ld+json']"):
            try:
                value = json.loads(script.string or script.get_text())
            except (json.JSONDecodeError, TypeError):
                continue
            for node in _json_ld_nodes(value):
                raw_date = (
                    node.get("datePublished")
                    or node.get("dateCreated")
                    or node.get("dateModified")
                )
                published_at, date_only = parse_date(str(raw_date or ""), now)
                raw_url = node.get("url") or source["url"]
                url = canonical_url(str(raw_url), source["url"])
                if published_at and url and _html_url_is_allowed(source, url):
                    title = str(
                        node.get("headline") or node.get("name") or "未命名更新"
                    ).strip()
                    items.append(
                        (
                            UpdateItem(
                                title, url, published_at.isoformat(), str(raw_date)
                            ),
                            published_at,
                            date_only,
                        )
                    )

        for time_element in soup.find_all("time"):
            raw_date = str(
                time_element.get("datetime")
                or time_element.get_text(" ", strip=True)
            )
            published_at, date_only = parse_date(raw_date, now)
            container = (
                time_element.find_parent(["article", "li", "section"])
                or time_element.parent
            )
            if not published_at or not isinstance(container, Tag):
                continue
            link = container.find("a", href=True)
            url = canonical_url(
                str(link.get("href")) if link else source["url"], source["url"]
            )
            if url and _html_url_is_allowed(source, url):
                items.append(
                    (
                        UpdateItem(
                            _container_title(container, link),
                            url,
                            published_at.isoformat(),
                            raw_date,
                        ),
                        published_at,
                        date_only,
                    )
                )

        selector = (
            "article, li, section, [class*='card'], [class*='post'], "
            "[class*='release'], [class*='changelog']"
        )
        for container in soup.select(selector):
            link = container.find("a", href=True)
            if not link:
                continue
            text = container.get_text(" ", strip=True)
            match = next(
                (pattern.search(text) for pattern in DATE_PATTERNS if pattern.search(text)),
                None,
            )
            if not match:
                continue
            raw_date = match.group(0)
            published_at, date_only = parse_date(raw_date, now)
            url = canonical_url(str(link.get("href")), source["url"])
            if published_at and url and _html_url_is_allowed(source, url):
                items.append(
                    (
                        UpdateItem(
                            _container_title(container, link),
                            url,
                            published_at.isoformat(),
                            raw_date,
                        ),
                        published_at,
                        date_only,
                    )
                )

    unique: dict[tuple[str, str], tuple[UpdateItem, datetime, bool]] = {}
    for item in items:
        unique.setdefault((item[0].url, item[0].title), item)
    return list(unique.values())


def discover_article_links(source: dict[str, Any], html: str) -> dict[str, str]:
    soup = BeautifulSoup(html, "html.parser")
    root = soup.find("main") or soup.body or soup
    source_host = urlparse(source["url"]).netloc
    links: dict[str, str] = {}
    for anchor in root.find_all("a", href=True):
        title = anchor.get_text(" ", strip=True)
        url = canonical_url(str(anchor.get("href")), source["url"])
        if len(title) < 4 or not url or urlparse(url).netloc != source_host:
            continue
        if not _html_url_is_allowed(source, url):
            continue
        path = urlparse(url).path.lower()
        if path in {"", "/"} or any(
            part in path for part in ("/login", "/signup", "/privacy", "/terms")
        ):
            continue
        links.setdefault(url, title[:180])
    return dict(list(links.items())[:300])


def extract_article_timed_item(
    source: dict[str, Any],
    url: str,
    fallback_title: str,
    content: bytes,
    now: datetime,
) -> tuple[UpdateItem, datetime, bool] | None:
    soup = BeautifulSoup(content, "html.parser")
    candidates: list[str] = []
    for selector in (
        "meta[property='article:published_time']",
        "meta[property='og:published_time']",
        "meta[name='publishdate']",
        "meta[name='date']",
        "meta[itemprop='datePublished']",
    ):
        element = soup.select_one(selector)
        if element and element.get("content"):
            candidates.append(str(element.get("content")))
    for script in soup.select("script[type='application/ld+json']"):
        try:
            value = json.loads(script.string or script.get_text())
        except (json.JSONDecodeError, TypeError):
            continue
        for node in _json_ld_nodes(value):
            raw_date = node.get("datePublished") or node.get("dateCreated")
            if raw_date:
                candidates.append(str(raw_date))
    for time_element in soup.find_all("time")[:5]:
        candidates.append(
            str(time_element.get("datetime") or time_element.get_text(" ", strip=True))
        )

    published_at: datetime | None = None
    date_only = False
    evidence = ""
    for candidate in candidates:
        published_at, date_only = parse_date(candidate, now)
        if published_at:
            evidence = candidate
            break
    if not published_at:
        return None
    title_meta = soup.select_one("meta[property='og:title']")
    heading = soup.find("h1")
    title = (
        str(title_meta.get("content", "")).strip()
        if title_meta
        else heading.get_text(" ", strip=True)
        if heading
        else fallback_title
    )
    return (
        UpdateItem(title or fallback_title, url, published_at.isoformat(), evidence),
        published_at,
        date_only,
    )


def scan_html_source(source, source_state, now, hours, baseline):
    content = fetch(source["url"]).text
    timed = extract_html_timed_items(source, content, now)
    links = (
        discover_article_links(source, content)
        if source.get("discover_links", True)
        else {}
    )
    if not timed and not links:
        raise ValueError("页面中没有找到可靠的文章链接或时间")
    start = now - timedelta(hours=hours)
    timed_updates = [] if baseline else [
        item
        for item, published, date_only in timed
        if date_is_in_window(published, date_only, start, now)
    ]
    can_compare = recent_state(source_state, hours, now)
    previous_links = set((source_state or {}).get("known_links", {}))
    new_links = set(links) - previous_links
    discovered = [] if baseline or not can_compare else [
        UpdateItem(links[url], url, now.isoformat(), "最近一次扫描后首次发现")
        for url in sorted(new_links)
    ]
    combined: dict[tuple[str, str], UpdateItem] = {}
    for item in [*timed_updates, *discovered]:
        combined.setdefault((item.url, item.title), item)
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
    next_state = {
        "last_checked_at": now.isoformat(),
        "known_links": links,
        "content_hash": content_fingerprint(content),
    }
    return result, next_state


def scan_fixed_source(source, source_state, now, hours, baseline):
    content = fetch(source["url"]).text
    fingerprint = content_fingerprint(content)
    can_compare = recent_state(source_state, hours, now)
    changed = bool(
        can_compare and source_state and source_state.get("content_hash") != fingerprint
    )
    if baseline:
        status, updates = "否", []
    elif not can_compare:
        status, updates = "未能确认", []
    elif changed:
        status = "是"
        updates = [
            UpdateItem(
                f"{source['name']}页面内容发生变化",
                source["url"],
                now.isoformat(),
                "与上次正文指纹比较",
            )
        ]
    else:
        status, updates = "否", []
    result = ScanResult(source["id"], source["name"], source["url"], status, updates)
    next_state = {
        "last_checked_at": now.isoformat(),
        "known_links": {},
        "content_hash": fingerprint,
    }
    return result, next_state
