"""① 抓正文和图片。复用参考仓库 scrape/scraper.py 的正文抽取思路（#noteContainer、标签段、评论区截断）。

增强：优先读 `window.__INITIAL_STATE__.note.noteDetailMap`，拿到精确发布时间、标签、互动数、原图列表；
DOM 文本解析为回退。评论区**不保存**。选择器集中在顶部常量，页面改版时只改这里。
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from domain.schemas import ImageFile, RawPost, SearchHit
from infra.browser import BlockedError, Human, detect_block, download_via_browser, random_delay

log = logging.getLogger(__name__)

DETAIL_URL = "https://www.xiaohongshu.com/explore/{id}?xsec_token={token}&xsec_source=pc_search"
SEL_CONTAINER = ["#noteContainer", "[class*='note-detail']", "[class*='note-container']"]
SEL_TITLE = ["#detail-title", ".note-content .title"]
SEL_DESC = ["#detail-desc", ".note-content .desc", ".note-text"]
SEL_DATE = [".note-content .date", ".bottom-container .date", "[class*='date']"]
SEL_IMAGES = [".swiper-slide img", "[class*='swiper'] img", ".media-container img", ".note-slider img"]
SEL_MODAL = ["#noteContainer", ".note-detail-mask", "[class*='note-container']"]
SEL_SCROLL = ".note-scroller"                                   # 弹窗右侧正文滚动区
SEL_NEXT_IMG = ".arrow-controller.right, .swiper-button-next"   # 下一张图
SEL_CLOSE = ".close-circle, .close-mask-dark, .close"

_JS_NOTE = """(id) => {
  const s = window.__INITIAL_STATE__; if (!s || !s.note) return null;
  let m = s.note.noteDetailMap; m = (m && (m._value || m._rawValue || m.value)) || m || {};
  const d = m[id] || Object.values(m)[0]; if (!d || !d.note) return null;
  const n = d.note;
  return {title: n.title || '', desc: n.desc || '', time: n.time || 0, type: n.type || '',
          tags: (n.tagList || []).map(t => t.name), user: (n.user || {}).userId || '',
          interact: n.interactInfo || {},
          images: (n.imageList || []).map(i => i.urlDefault || i.url || (i.infoList && i.infoList.length ? i.infoList[i.infoList.length-1].url : ''))};
}"""

# 小红书正文里话题标记形如 "#文科转码[话题]#"，页面渲染为 "#文科转码"；这里还原为页面展示形态
_TOPIC = re.compile(r"#([^#\[\]\n]+)\[话题\]#")


def render_desc(desc: str) -> str:
    return _TOPIC.sub(r"#\1", desc or "")


def parse_count(text) -> int:
    if text is None:
        return 0
    t = str(text).replace(",", "").strip()
    try:
        if "万" in t:
            return int(float(t.replace("万", "").replace("+", "")) * 10000)
        return int(float(t))
    except ValueError:
        return 0


def parse_date(text: str, now: Optional[datetime] = None) -> Optional[datetime]:
    """解析「2025-10-18」「10-18」「3天前」「昨天 12:30」「编辑于 10-18 上海」等。"""
    now = now or datetime.now()
    t = (text or "").replace("编辑于", "").strip()
    if m := re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", t):
        return datetime(int(m[1]), int(m[2]), int(m[3]))
    if m := re.search(r"(\d+)\s*分钟前", t):
        return now - timedelta(minutes=int(m[1]))
    if m := re.search(r"(\d+)\s*小时前", t):
        return now - timedelta(hours=int(m[1]))
    if m := re.search(r"(\d+)\s*天前", t):
        return now - timedelta(days=int(m[1]))
    if "昨天" in t:
        return now - timedelta(days=1)
    if "今天" in t or "刚刚" in t:
        return now
    if m := re.search(r"(\d{1,2})-(\d{1,2})", t):
        d = datetime(now.year, int(m[1]), int(m[2]))
        return d if d <= now else d.replace(year=now.year - 1)   # 跨年：未来日期视为去年
    return None


def _first_text(page, sels: list[str]) -> str:
    for s in sels:
        el = page.query_selector(s)
        if el:
            t = el.inner_text().strip()
            if t:
                return t
    return ""


def _dom_fallback(page, hit: SearchHit) -> RawPost:
    title = _first_text(page, SEL_TITLE) or hit.title
    desc = _first_text(page, SEL_DESC)
    tags: list[str] = []
    body_lines = []
    for line in desc.split("\n"):
        words = line.split()
        if words and all(w.startswith("#") for w in words):
            tags += [w.lstrip("#") for w in words]
        else:
            body_lines.append(line)
    imgs = []
    for s in SEL_IMAGES:
        for im in page.query_selector_all(s):
            src = im.get_attribute("src") or ""
            if src.startswith("http") and src not in imgs and "avatar" not in src:
                imgs.append(src)
        if imgs:
            break
    return RawPost(post_id=hit.post_id, url=hit.url, title=title, body="\n".join(body_lines).strip(),
                   tags=tags, publish_time=parse_date(_first_text(page, SEL_DATE)),
                   image_urls=imgs[:20], keyword=hit.keyword)


def _note_to_raw(data: dict, hit: SearchHit) -> RawPost:
    it = data.get("interact") or {}
    ts = data.get("time") or 0
    return RawPost(
        post_id=hit.post_id, url=f"https://www.xiaohongshu.com/explore/{hit.post_id}",
        title=data["title"] or hit.title, body=render_desc(data["desc"]), tags=data.get("tags") or [],
        author_id=data.get("user") or "",
        publish_time=datetime.fromtimestamp(ts / 1000) if ts else None,
        like_count=parse_count(it.get("likedCount")), collect_count=parse_count(it.get("collectedCount")),
        comment_count=parse_count(it.get("commentCount")),
        image_urls=[u for u in data.get("images") or [] if u][:20], keyword=hit.keyword)


def find_card(page, post_id: str):
    """在当前搜索结果页里找到某个帖子的卡片封面链接。"""
    for sel in (f"section.note-item a.cover[href*='{post_id}']", f"section.note-item a[href*='{post_id}']",
                f".note-item a[href*='{post_id}']"):
        el = page.query_selector(sel)
        if el:
            return el
    return None


def open_from_search(page, hit: SearchHit, human: Human, read: bool = True, read_base: float = 8.0) -> RawPost:
    """在搜索结果页上像人一样点开卡片：滚到可见 → 鼠标移过去点击 → 弹窗里阅读 → Esc 关闭。
    不直接跳转帖子链接（直接带 xsec_token 访问详情页是明显的机器特征）。"""
    card = find_card(page, hit.post_id)
    if card is None:
        raise LookupError(f"搜索页上找不到卡片 {hit.post_id}")
    human.click_element(card)
    try:
        page.wait_for_selector(",".join(SEL_MODAL), timeout=12000)
    except Exception:
        pass
    human.pause(1.8, 1.0, 4)
    blocked = detect_block(page)
    if blocked and blocked != "login_required":
        raise BlockedError(blocked)
    data = None
    try:
        data = page.evaluate(_JS_NOTE, hit.post_id)
    except Exception:
        pass
    raw = _note_to_raw(data, hit) if data and (data.get("desc") or data.get("title")) else _dom_fallback(page, hit)
    if read:
        human.read(len(raw.title) + len(raw.body), len(raw.image_urls), SEL_SCROLL, SEL_NEXT_IMG, base=read_base)
    return raw


def close_note(page, human: Human) -> None:
    """按 Esc 或点关闭按钮回到搜索结果页。"""
    try:
        page.keyboard.press("Escape")
        human.pause(1.0, 0.5, 2.5)
        if page.query_selector(",".join(SEL_MODAL)):
            btn = page.query_selector(SEL_CLOSE)
            if btn:
                human.click_element(btn)
                human.pause(1.0, 0.5, 2.5)
    except Exception:
        pass


def fetch_post(page, hit: SearchHit) -> RawPost:
    """直接访问详情页（仅作调试回退，抓取流程不再使用）。"""
    page.goto(DETAIL_URL.format(id=hit.post_id, token=hit.xsec_token), wait_until="domcontentloaded",
              timeout=30000)
    random_delay(1.5, 3)
    blocked = detect_block(page)
    if blocked and blocked != "login_required":
        raise BlockedError(blocked)
    data = None
    try:
        data = page.evaluate(_JS_NOTE, hit.post_id)
    except Exception:
        pass
    if not data or not (data.get("desc") or data.get("title")):
        return _dom_fallback(page, hit)
    return _note_to_raw(data, hit)


def download_images(page, raw: RawPost, dir: Path, human: Human | None = None) -> list[ImageFile]:
    """用浏览器会话逐张下载，图与图之间短停。"""
    out: list[ImageFile] = []
    for i, url in enumerate(raw.image_urls):
        p = dir / raw.post_id / f"{i:02d}.jpg"
        if download_via_browser(page, url, p):
            out.append(ImageFile(idx=i, path=str(p), url=url))
        if human:
            human.sleep(human.rng.uniform(0.3, 1.2))
    return out
