"""① 搜帖子列表。复用参考仓库 search/searcher.py：拼搜索 URL、滚动加载、解析卡片、风控检测。

增强：优先读取页面 `window.__INITIAL_STATE__.search.feeds`（带 xsec_token，可直链详情页），
DOM 解析作为回退（参考仓库的多候选选择器做法）。
"""
from __future__ import annotations

import logging
import re
from urllib.parse import parse_qs, quote, urlparse

from domain.schemas import SearchHit
from infra.browser import BlockedError, detect_block, random_delay

log = logging.getLogger(__name__)

SEARCH_URL = "https://www.xiaohongshu.com/search_result?keyword={kw}&source=web_search_result_notes"
BASE = "https://www.xiaohongshu.com"
CARD_SELECTORS = ["section.note-item", ".note-item"]
SORT_LABELS = {"time_descending": "最新", "popularity_descending": "最热", "general": "综合"}

_JS_FEEDS = """() => {
  const s = window.__INITIAL_STATE__; if (!s || !s.search) return [];
  let f = s.search.feeds; f = (f && (f._value || f._rawValue || f.value)) || f || [];
  return Array.from(f).filter(x => x && x.id && (x.noteCard || x.note_card)).map(x => {
    const c = x.noteCard || x.note_card || {};
    return {id: x.id, token: x.xsecToken || x.xsec_token || '',
            title: c.displayTitle || c.display_title || '', user: (c.user || {}).nickname || ''};
  });
}"""


def _apply_sort(page, sort: str) -> None:
    """点击筛选里的「最新」。页面结构变化时静默跳过（仍返回综合排序结果）。"""
    label = SORT_LABELS.get(sort)
    if not label or label == "综合":
        return
    try:
        page.hover(".filter", timeout=3000)
        page.wait_for_timeout(600)
        page.get_by_text(label, exact=True).first.click(timeout=3000)
        page.wait_for_timeout(2500)
    except Exception:
        log.info("未能切换到「%s」排序，使用默认排序", label)


def _parse_dom_cards(page, keyword: str) -> list[SearchHit]:
    hits: list[SearchHit] = []
    cards = []
    for sel in CARD_SELECTORS:
        cards = page.query_selector_all(sel)
        if cards:
            break
    for card in cards:
        try:
            link = card.query_selector("a.cover") or card.query_selector("a[href*='/search_result/']") \
                or card.query_selector("a[href*='/explore/']")
            if not link:
                continue
            href = link.get_attribute("href") or ""
            m = re.search(r"/(?:explore|search_result|discovery/item)/([0-9a-f]{24})", href)
            if not m:
                continue
            token = parse_qs(urlparse(href).query).get("xsec_token", [""])[0]
            title_el = card.query_selector(".title, [class*='title']")
            author_el = card.query_selector(".author .name, [class*='author'] [class*='name']")
            hits.append(SearchHit(post_id=m.group(1), url=f"{BASE}/explore/{m.group(1)}",
                                  title=(title_el.inner_text().strip() if title_el else ""),
                                  author_name=(author_el.inner_text().strip() if author_el else ""),
                                  keyword=keyword, xsec_token=token))
        except Exception:
            continue
    return hits


def search_posts(page, keyword: str, count: int, sort: str = "time_descending",
                 max_scrolls: int = 15) -> list[SearchHit]:
    page.goto(SEARCH_URL.format(kw=quote(keyword)), wait_until="domcontentloaded", timeout=30000)
    random_delay(1.5, 3)
    blocked = detect_block(page)
    if blocked:
        raise BlockedError(blocked)
    try:
        page.wait_for_selector(",".join(CARD_SELECTORS), timeout=15000)
    except Exception:
        log.warning("搜索无结果或加载超时：%s", keyword)
        return []
    _apply_sort(page, sort)

    seen: dict[str, SearchHit] = {}
    for _ in range(max_scrolls):
        feeds = []
        try:
            feeds = page.evaluate(_JS_FEEDS) or []
        except Exception:
            pass
        for f in feeds:
            if f["id"] not in seen:
                seen[f["id"]] = SearchHit(post_id=f["id"], url=f"{BASE}/explore/{f['id']}", title=f["title"],
                                          author_name=f["user"], keyword=keyword, xsec_token=f["token"])
        if not feeds:
            for h in _parse_dom_cards(page, keyword):
                seen.setdefault(h.post_id, h)
        if len(seen) >= count:
            break
        page.evaluate("window.scrollBy(0, window.innerHeight * 2)")
        random_delay(0.8, 1.6)
        if detect_block(page):
            raise BlockedError(detect_block(page))
    hits = list(seen.values())[:count]
    log.info("搜索「%s」得到 %d 条", keyword, len(hits))
    return hits
