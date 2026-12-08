"""Named site-adapter rules and their collector."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta

from bs4 import BeautifulSoup

from competitor_brief.collectors.web.common import (
    canonical_url,
    date_is_in_window,
    parse_date,
    recent_state,
)
from competitor_brief.collectors.web.html import (
    discover_article_links,
    extract_article_timed_item,
    extract_html_timed_items,
)
from competitor_brief.domain.models import ScanResult, UpdateItem
from competitor_brief.infrastructure.network.browser import render_page_html
from competitor_brief.infrastructure.network.http import fetch


@dataclass(frozen=True)
class SiteAdapter:
    link_path_regex: str
    follow_articles: bool = True
    render_js: bool = False
    wait_ms: int = 6_000
    max_links: int = 24
    mode: str = "articles"
    item_selector: str | None = None
    date_selector: str | None = None
    title_selector: str | None = None
    link_selector: str | None = None
    require_published_date: bool = False


def microsoft_signal() -> SiteAdapter:
    return SiteAdapter(r"/(?:signal/articles|source)/", max_links=30)


def go_planet() -> SiteAdapter:
    return SiteAdapter(r"^/in-the-know/(?!page/)[^/]+/?$", max_links=15)


def airtable_newsroom() -> SiteAdapter:
    return SiteAdapter(r"^/newsroom/[^/]+/?$", max_links=20)


def smartsheet_product_updates() -> SiteAdapter:
    return SiteAdapter(
        r"^/content-center/product-insights/product-updates/[^/]+/?$", max_links=20
    )


def glean_blog() -> SiteAdapter:
    return SiteAdapter(r"^/blog/[^/]+/?$", max_links=30)


def glean_product_updates() -> SiteAdapter:
    return SiteAdapter(r"^/product-drop/[^/]+/?$", max_links=15)


def cursor_blog() -> SiteAdapter:
    return SiteAdapter(r"^/blog/(?!topic/)[^/]+/?$", max_links=30)


def lovable_changelog() -> SiteAdapter:
    return SiteAdapter(
        r"^/changelog", follow_articles=False, mode="dated_sections", max_links=30
    )


def lovable_blog() -> SiteAdapter:
    return SiteAdapter(r"^/blog/[^/]+/?$", max_links=30)


def anthropic_newsroom() -> SiteAdapter:
    return SiteAdapter(r"^/news/[^/]+/?$", max_links=30)


def manus_blog() -> SiteAdapter:
    return SiteAdapter(r"^/(?:zh-cn/)?blog/[^/]+/?$", max_links=30)


def genspark_blog() -> SiteAdapter:
    return SiteAdapter(r"^/(?:[a-z]{2}/)?blog/[^/]+/?$", max_links=30)


def copilot_blog() -> SiteAdapter:
    return SiteAdapter(r"^/en-us/microsoft-copilot/blog/[^/]+/.+", max_links=30)


def copilot_monthly_updates() -> SiteAdapter:
    return SiteAdapter(
        r"^/en-us/microsoft-copilot/blog/copilot-studio/.+", max_links=30
    )


def a16z_ai() -> SiteAdapter:
    return SiteAdapter(
        r"^/(?:podcast|article|announcement)/[^/]+/?$",
        max_links=35,
        require_published_date=True,
    )


def a16z_news_content() -> SiteAdapter:
    return SiteAdapter(
        r"^/(?:podcast|article|announcement)/[^/]+/?$",
        max_links=35,
        require_published_date=True,
    )


def bvp_atlas() -> SiteAdapter:
    return SiteAdapter(
        r"^/atlas/[^/]+/?$", max_links=35, require_published_date=True
    )


def sequoia_stories() -> SiteAdapter:
    return SiteAdapter(
        r"^/article/[^/]+/?$", max_links=35, require_published_date=True
    )


ADAPTERS = {
    "microsoft_signal": microsoft_signal,
    "go_planet": go_planet,
    "airtable_newsroom": airtable_newsroom,
    "smartsheet_product_updates": smartsheet_product_updates,
    "glean_blog": glean_blog,
    "glean_product_updates": glean_product_updates,
    "cursor_blog": cursor_blog,
    "lovable_changelog": lovable_changelog,
    "lovable_blog": lovable_blog,
    "anthropic_newsroom": anthropic_newsroom,
    "manus_blog": manus_blog,
    "genspark_blog": genspark_blog,
    "copilot_blog": copilot_blog,
    "copilot_monthly_updates": copilot_monthly_updates,
    "a16z_ai": a16z_ai,
    "a16z_news_content": a16z_news_content,
    "bvp_atlas": bvp_atlas,
    "sequoia_stories": sequoia_stories,
}


def get_adapter(name: str) -> SiteAdapter:
    try:
        return ADAPTERS[name]()
    except KeyError as exc:
        raise ValueError(f"未知逐站适配器：{name}") from exc


def extract_special_records(
    name: str, html: str, source_url: str
) -> list[dict[str, str]]:
    soup = BeautifulSoup(html, "html.parser")
    records: list[dict[str, str]] = []
    if name == "lovable_changelog":
        for card in soup.select(".update-container[id]"):
            anchor = card.select_one("a[aria-label^='Navigate to changelog:']")
            label = str(anchor.get("aria-label", "")) if anchor else ""
            raw_date = label.partition(":")[2].strip() or str(card.get("id", "")).replace(
                "-", " "
            )
            headings = [
                heading.get_text(" ", strip=True).lstrip("\u200b ")
                for heading in card.find_all("h3")[:3]
            ]
            records.append(
                {
                    "title": "；".join(headings) or f"Lovable Changelog {raw_date}",
                    "url": f"{source_url}#{card.get('id')}",
                    "date": raw_date,
                }
            )
    return records


def scan_site_adapter_source(source, source_state, now, hours, baseline):
    adapter_name = str(source["adapter"])
    adapter = get_adapter(adapter_name)
    content = (
        render_page_html(source["url"], adapter.wait_ms)
        if adapter.render_js
        else fetch(source["url"]).text
    )
    adapted = dict(source)
    adapted.update(
        {"link_path_regex": adapter.link_path_regex, "use_generic_timed_items": True}
    )
    links = discover_article_links(adapted, content)
    timed = extract_html_timed_items(adapted, content, now)
    list_url = canonical_url(source["url"], source["url"])
    timed = [item for item in timed if item[0].url != list_url]

    for record in extract_special_records(adapter_name, content, source["url"]):
        published_at, date_only = parse_date(record["date"], now)
        if not published_at:
            continue
        item = UpdateItem(
            record["title"],
            record["url"],
            published_at.isoformat(),
            record["date"],
        )
        timed.append((item, published_at, date_only))
        links.setdefault(record["url"], record["title"])

    can_compare = recent_state(source_state, hours, now)
    previous_links = set((source_state or {}).get("known_links", {}))

    if adapter.follow_articles and links and not baseline:
        timed_urls = {item.url for item, _, _ in timed}
        if can_compare:
            article_pairs = [
                pair
                for pair in links.items()
                if pair[0] not in timed_urls and pair[0] not in previous_links
            ]
        else:
            article_pairs = [pair for pair in links.items() if pair[0] not in timed_urls]
        article_pairs = article_pairs[: min(adapter.max_links, 10)]

        def fetch_article(pair: tuple[str, str]):
            url, title = pair
            try:
                return extract_article_timed_item(
                    source, url, title, fetch(url, timeout=12).content, now
                )
            except Exception:
                return None

        if article_pairs:
            with ThreadPoolExecutor(max_workers=min(6, len(article_pairs))) as executor:
                timed.extend(
                    item for item in executor.map(fetch_article, article_pairs) if item
                )

    unique_timed: dict[tuple[str, str], tuple[UpdateItem, datetime, bool]] = {}
    for item in timed:
        unique_timed.setdefault((item[0].url, item[0].title), item)
    timed = list(unique_timed.values())
    if not links and not timed:
        raise ValueError("适配后的页面中没有找到文章链接或发布时间")

    start = now - timedelta(hours=hours)
    timed_updates = [] if baseline else [
        item
        for item, published, date_only in timed
        if date_is_in_window(published, date_only, start, now)
    ]
    discovered = []
    if not baseline and can_compare and not adapter.require_published_date:
        discovered = [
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


__all__ = [
    "SiteAdapter",
    "microsoft_signal",
    "go_planet",
    "airtable_newsroom",
    "smartsheet_product_updates",
    "glean_blog",
    "glean_product_updates",
    "cursor_blog",
    "lovable_changelog",
    "lovable_blog",
    "anthropic_newsroom",
    "manus_blog",
    "genspark_blog",
    "copilot_blog",
    "copilot_monthly_updates",
    "a16z_ai",
    "a16z_news_content",
    "bvp_atlas",
    "sequoia_stories",
    "ADAPTERS",
    "get_adapter",
    "extract_special_records",
    "scan_site_adapter_source",
]
