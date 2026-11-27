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
from infra.browser import BlockedError, detect_block, download, random_delay

log = logging.getLogger(__name__)

DETAIL_URL = "https://www.xiaohongshu.com/explore/{id}?xsec_token={token}&xsec_source=pc_search"
SEL_CONTAINER = ["#noteContainer", "[class*='note-detail']", "[class*='note-container']"]
SEL_TITLE = ["#detail-title", ".note-content .title"]
SEL_DESC = ["#detail-desc", ".note-content .desc", ".note-text"]
SEL_DATE = [".note-content .date", ".bottom-container .date", "[class*='date']"]
SEL_IMAGES = [".swiper-slide img", "[class*='swiper'] img", ".media-container img", ".note-slider img"]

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


def fetch_post(page, hit: SearchHit) -> RawPost:
    page.goto(DETAIL_URL.format(id=hit.post_id, token=hit.xsec_token), wait_until="domcontentloaded",
              timeout=30000)
    random_delay(1.5, 3)
    blocked = detect_block(page)
    if blocked and blocked != "login_required":
        raise BlockedError(blocked)
    try:
        page.wait_for_selector(",".join(SEL_CONTAINER + SEL_DESC), timeout=12000)
    except Exception:
        pass
    data = None
    try:
        data = page.evaluate(_JS_NOTE, hit.post_id)
    except Exception:
        pass
    if not data or not (data.get("desc") or data.get("title")):
        log.info("INITIAL_STATE 不可用，回退 DOM 解析：%s", hit.post_id)
        return _dom_fallback(page, hit)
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


def download_images(raw: RawPost, dir: Path) -> list[ImageFile]:
    out: list[ImageFile] = []
    for i, url in enumerate(raw.image_urls):
        p = dir / raw.post_id / f"{i:02d}.jpg"
        if download(url, p):
            out.append(ImageFile(idx=i, path=str(p), url=url))
    return out
