"""Playwright 浏览器（复用参考仓库 search/searcher.py 的持久化登录 + 风控检测），并加入「人手操作」。

防风控要点：
- 不写死 User-Agent，用本机真实 Chrome 自带的（写死的版本号与真实内核不一致本身就是机器特征）；
- 操作都经过 Human：滚轮滚动、鼠标沿曲线移动后点击、按内容长度阅读停留，停顿时长为长尾随机分布；
- 图片用浏览器自己的会话（同一 Cookie / UA / Referer）逐张下载，中间有间隔。
"""
from __future__ import annotations

import logging
import math
import random
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator, Optional

log = logging.getLogger(__name__)

USER_DATA_DIR = Path.home() / ".xhs_browser_profile"


class BlockedError(Exception):
    """检测到验证码 / 访问频繁 / 需要登录：立即停止，提示人工处理。"""


def random_delay(lo: float = 2, hi: float = 5) -> None:
    time.sleep(random.uniform(lo, hi))


def long_tail(base: float, lo: float, hi: float, rng: random.Random = random, sigma: float = 0.35) -> float:
    """以 base 为中位数的对数正态随机时长，截断到 [lo, hi]。偶尔会明显更长，像人走神。"""
    return max(lo, min(hi, base * math.exp(rng.gauss(0, sigma))))


@contextmanager
def open_page(headless: bool = False, user_data_dir: Optional[Path] = None) -> Iterator:
    from playwright.sync_api import sync_playwright
    profile = user_data_dir or USER_DATA_DIR
    profile.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        kwargs = dict(user_data_dir=str(profile), headless=headless, viewport={"width": 1280, "height": 860},
                      locale="zh-CN", args=["--disable-blink-features=AutomationControlled"])
        try:
            ctx = pw.chromium.launch_persistent_context(channel="chrome", **kwargs)
        except Exception:
            ctx = pw.chromium.launch_persistent_context(**kwargs)  # 回退 Playwright 自带 Chromium
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            yield page
        finally:
            ctx.close()


def detect_block(page) -> Optional[str]:
    """沿用参考仓库 _detect_block。"""
    url = page.url.lower()
    title = page.title().lower()
    html = page.content().lower()
    if "captcha" in url or "安全验证" in title or "安全验证" in html:
        return "captcha_detected"
    if "验证" in html and ("滑块" in html or "点击" in html) and "website-login" not in url:
        return "captcha_detected"
    if "访问频繁" in html or "请稍后再试" in html:
        return "rate_limited"
    if "login" in url:
        return "login_required"
    return None


def wait_for_login(page, timeout_s: int = 180) -> bool:
    """非 headless 模式下等待用户扫码登录。登录成功的判据：登录弹窗消失且出现个人入口。"""
    for _ in range(timeout_s):
        try:
            if not page.query_selector(".login-container, .login-modal") and \
               page.query_selector("li.user, .user.side-bar-component, a[href*='/user/profile/']"):
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


class Human:
    """模拟人手：所有等待都走 self.sleep，测试时可注入假的 sleep。"""

    def __init__(self, page, sleep: Callable[[float], None] = time.sleep, rng: random.Random | None = None):
        self.page = page
        self.sleep = sleep
        self.rng = rng or random.Random()
        self._mouse = (640.0, 430.0)

    def pause(self, base: float, lo: float, hi: float) -> float:
        t = long_tail(base, lo, hi, self.rng)
        self.sleep(t)
        return t

    def wheel(self, dy: float) -> None:
        """分几下滚动，每下之间短停，不一次跳到底。"""
        steps = max(1, int(abs(dy) // 220))
        for _ in range(steps):
            self.page.mouse.wheel(0, (dy / steps) * self.rng.uniform(0.8, 1.2))
            self.sleep(self.rng.uniform(0.12, 0.45))

    def move_to(self, x: float, y: float) -> None:
        """鼠标沿带弧度的路径移动（二次贝塞尔），而不是瞬移。"""
        x0, y0 = self._mouse
        cx = (x0 + x) / 2 + self.rng.uniform(-120, 120)
        cy = (y0 + y) / 2 + self.rng.uniform(-80, 80)
        n = self.rng.randint(12, 24)
        for i in range(1, n + 1):
            t = i / n
            px = (1 - t) ** 2 * x0 + 2 * (1 - t) * t * cx + t ** 2 * x
            py = (1 - t) ** 2 * y0 + 2 * (1 - t) * t * cy + t ** 2 * y
            self.page.mouse.move(px, py)
            self.sleep(self.rng.uniform(0.008, 0.025))
        self._mouse = (x, y)

    def click_element(self, el) -> bool:
        """滚到可见 → 移动鼠标到元素内随机一点 → 稍停 → 点击。"""
        el.scroll_into_view_if_needed(timeout=5000)
        self.sleep(self.rng.uniform(0.3, 0.8))
        box = el.bounding_box()
        if not box:
            return False
        x = box["x"] + box["width"] * self.rng.uniform(0.3, 0.7)
        y = box["y"] + box["height"] * self.rng.uniform(0.3, 0.7)
        self.move_to(x, y)
        self.sleep(self.rng.uniform(0.15, 0.6))
        self.page.mouse.click(x, y)
        return True

    def read(self, chars: int, images: int, scroll_sel: Optional[str] = None,
             next_img_sel: Optional[str] = None, base: float = 8.0, hi: float = 45.0) -> float:
        """阅读停留：时长随正文长度和图片数增加；期间滚动正文、翻几张图。返回停留秒数。"""
        target = long_tail(base + chars / 60 + min(images, 8) * 1.5, 5, hi, self.rng)
        spent = 0.0
        flips = min(images - 1, self.rng.randint(1, 4)) if images > 1 else 0
        for _ in range(flips):
            if next_img_sel:
                try:
                    btn = self.page.query_selector(next_img_sel)
                    if btn:
                        self.click_element(btn)
                except Exception:
                    pass
            t = self.rng.uniform(1.2, 3.5)
            self.sleep(t)
            spent += t
        while spent < target:
            if scroll_sel and self.rng.random() < 0.6:
                try:
                    self.page.eval_on_selector(scroll_sel, "(el, d) => el.scrollBy(0, d)", self.rng.randint(150, 420))
                except Exception:
                    pass
            t = min(self.rng.uniform(2, 6), target - spent)
            self.sleep(t)
            spent += t
        return spent


def download_via_browser(page, url: str, path: Path, timeout_ms: int = 20000) -> bool:
    """用浏览器自己的会话下载图片（Cookie/UA/Referer 与浏览一致）。"""
    if path.exists() and path.stat().st_size > 0:
        return True
    try:
        r = page.context.request.get(url, headers={"Referer": "https://www.xiaohongshu.com/"}, timeout=timeout_ms)
        if r.ok:
            body = r.body()
            if body:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
                return True
    except Exception as e:
        log.warning("图片下载失败 %s: %s", url[:80], e)
    return False
