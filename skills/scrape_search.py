"""① 搜帖子列表（只读卡片，不点开）。复用参考仓库 search/searcher.py：搜索 URL、滚动加载、解析卡片、风控检测。

- 优先读 `window.__INITIAL_STATE__.search.feeds`：帖子 ID、xsec_token、标题、作者、点赞数、笔记类型，
  这些都是搜索页本来就加载的数据，读取它们不会向平台多发请求；DOM 解析作为回退。
- 用 Human 的滚轮分段滚动，不用 window.scrollBy 一次跳到底。
- 页面停留在搜索结果页，后续由 scrape_fetch 在这一页上「点开」卡片。
"""
from __future__ import annotations

import logging
import re
from urllib.parse import parse_qs, quote, urlparse

from domain.schemas import SearchHit
from infra.browser import BlockedError, Human, detect_block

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
    const it = c.interactInfo || c.interact_info || {};
    return {id: x.id, token: x.xsecToken || x.xsec_token || '', type: c.type || '',
            title: c.displayTitle || c.display_title || '', user: (c.user || {}).nickname || '',
            likes: String(it.likedCount || it.liked_count || '0')};
  });
}"""


def parse_count(text) -> int:
    t = str(text or "0").replace(",", "").strip()
    try:
        return int(float(t.replace("万", "").replace("+", "")) * 10000) if "万" in t else int(float(t))
    except ValueError:
        return 0


def _apply_sort(page, human: Human, sort: str) -> None:
    """悬停筛选按钮再点「最新」。页面结构变化时静默跳过（仍返回综合排序结果）。"""
    label = SORT_LABELS.get(sort)
    if not label or label == "综合":
        return
    try:
        flt = page.query_selector(".filter")
        if flt:
            box = flt.bounding_box()
            human.move_to(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            human.sleep(0.8)
        opt = page.get_by_text(label, exact=True).first
        opt.wait_for(timeout=3000)
        human.click_element(opt.element_handle())
        human.pause(2.5, 1.5, 5)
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
            like_el = card.query_selector(".like-wrapper .count, [class*='like'] [class*='count']")
            hits.append(SearchHit(post_id=m.group(1), url=f"{BASE}/explore/{m.group(1)}",
                                  title=(title_el.inner_text().strip() if title_el else ""),
                                  author_name=(author_el.inner_text().strip() if author_el else ""),
                                  likes=parse_count(like_el.inner_text() if like_el else 0),
                                  note_type="video" if card.query_selector(".play-icon, [class*='video']") else "normal",
                                  keyword=keyword, xsec_token=token))
        except Exception:
            continue
    return hits


def search_posts(page, keyword: str, count: int, sort: str = "time_descending", max_scrolls: int = 8,
                 human: Human | None = None) -> list[SearchHit]:
    human = human or Human(page)
    page.goto(SEARCH_URL.format(kw=quote(keyword)), wait_until="domcontentloaded", timeout=30000)
    human.pause(2.5, 1.5, 6)
    blocked = detect_block(page)
    if blocked:
        raise BlockedError(blocked)
    try:
        page.wait_for_selector(",".join(CARD_SELECTORS), timeout=15000)
    except Exception:
        log.warning("搜索无结果或加载超时：%s", keyword)
        return []
    _apply_sort(page, human, sort)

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
                                          author_name=f["user"], keyword=keyword, xsec_token=f["token"],
                                          likes=parse_count(f["likes"]), note_type=f["type"], rank=len(seen))
        if not feeds:
            for h in _parse_dom_cards(page, keyword):
                if h.post_id not in seen:
                    seen[h.post_id] = h.model_copy(update={"rank": len(seen)})
        if len(seen) >= count:
            break
        human.wheel(human.rng.uniform(600, 1100))       # 像人一样边看边往下刷
        human.pause(1.8, 0.8, 5)
        if detect_block(page):
            raise BlockedError(detect_block(page))
    hits = list(seen.values())[:count]
    # 滚回顶部附近，后续点开时从上往下看
    human.wheel(-human.rng.uniform(2000, 3500))
    log.info("搜索「%s」得到 %d 张卡片", keyword, len(hits))
    return hits
