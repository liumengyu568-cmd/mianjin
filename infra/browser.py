"""Playwright 浏览器（复用参考仓库 search/searcher.py 的持久化登录 + 风控检测）。"""
from __future__ import annotations

import logging
import random
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

import httpx

log = logging.getLogger(__name__)

USER_DATA_DIR = Path.home() / ".xhs_browser_profile"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


class BlockedError(Exception):
    """检测到验证码 / 访问频繁 / 需要登录：立即停止，提示人工处理。"""


def random_delay(lo: float = 2, hi: float = 5) -> None:
    time.sleep(random.uniform(lo, hi))


@contextmanager
def open_page(headless: bool = True, user_data_dir: Optional[Path] = None) -> Iterator:
    from playwright.sync_api import sync_playwright
    profile = user_data_dir or USER_DATA_DIR
    profile.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        kwargs = dict(user_data_dir=str(profile), headless=headless,
                      viewport={"width": 1280, "height": 900}, user_agent=UA, locale="zh-CN",
                      args=["--disable-blink-features=AutomationControlled"])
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
    """非 headless 模式下等待用户扫码登录。登录成功的判据：出现「我」的个人页入口 / 登录弹窗消失。"""
    for _ in range(timeout_s):
        try:
            if not page.query_selector(".login-container, .login-modal") and \
               page.query_selector("li.user, .user.side-bar-component, a[href*='/user/profile/']"):
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


def download(url: str, path: Path, timeout: float = 20) -> bool:
    if path.exists() and path.stat().st_size > 0:
        return True
    try:
        r = httpx.get(url, timeout=timeout, headers={"User-Agent": UA, "Referer": "https://www.xiaohongshu.com/"},
                      follow_redirects=True)
        if r.status_code == 200 and r.content:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(r.content)
            return True
    except Exception as e:
        log.warning("图片下载失败 %s: %s", url[:80], e)
    return False
