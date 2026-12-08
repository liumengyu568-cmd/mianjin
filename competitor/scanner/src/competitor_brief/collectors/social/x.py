"""抓取配置中 X 账号最近若干小时的公开帖子，不调用 X API。"""

from __future__ import annotations

import argparse
import math
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from playwright.sync_api import (
    BrowserContext,
    Error as PlaywrightError,
    TimeoutError as PlaywrightTimeoutError,
    sync_playwright,
)

from competitor_brief.domain.models import ScanResult, UpdateItem
from competitor_brief.infrastructure.config import load_x_accounts
from competitor_brief.infrastructure.paths import CONFIG_DIR, PROJECT_ROOT, STATE_DIR


ROOT = PROJECT_ROOT
DEFAULT_ACCOUNTS_PATH = CONFIG_DIR / "x_accounts.json"
PROFILE_DIR = STATE_DIR / "x-browser-profile"
TWITTER_EPOCH_MS = 1_288_834_974_657
STATUS_PATH_RE = re.compile(r"^/([^/]+)/status/(\d+)$", re.IGNORECASE)
TIME_LABEL_RE = re.compile(
    r"^(?:\d+[smhd]|\d+秒|\d+分钟|\d+小时|\d+天|"
    r"\d{1,2}月\d{1,2}日|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2})$",
    re.IGNORECASE,
)
UI_LINES = {
    "more", "show more", "play", "pause", "view media", "image", "reply",
    "repost", "like", "view count", "bookmark", "share", "更多", "显示更多",
    "回复", "转发", "喜欢", "查看", "书签", "分享", "已置顶", "pinned",
}


@dataclass
class XPost:
    handle: str
    post_id: str
    url: str
    published_at: datetime
    text: str


@dataclass
class XAccountResult:
    order: int
    category: str
    company: str
    handle: str
    importance: str
    status: str
    posts: list[XPost] = field(default_factory=list)
    error: str = ""


def failed_account_results(
    accounts: list[dict[str, Any]],
    error: str,
) -> list[XAccountResult]:
    """浏览器整体无法启动时，仍为每个账号保留一行未能确认结果。"""

    return [
        XAccountResult(
            order=int(account["order"]),
            category=str(account["category"]),
            company=str(account["company"]),
            handle=str(account["handle"]),
            importance=str(account["importance"]),
            status="未能确认",
            error=error[:300],
        )
        for account in accounts
    ]


def to_scan_results(results: list[XAccountResult]) -> list[ScanResult]:
    """把 X 结果转换成主项目统一使用的三列表格数据。"""

    converted: list[ScanResult] = []
    for result in results:
        profile_url = f"https://x.com/{result.handle}"
        updates = [
            UpdateItem(
                title=post.text or f"@{result.handle} 发布了新帖子",
                url=post.url,
                published_at=post.published_at.isoformat(),
                time_evidence="由 X 帖子 Snowflake ID 还原",
            )
            for post in result.posts
        ]
        converted.append(
            ScanResult(
                source_id=f"x-{result.handle.casefold()}",
                website_name=f"{result.company} · X @{result.handle}",
                source_url=profile_url,
                status=result.status,
                updates=updates,
                error=result.error or None,
            )
        )
    return converted


def snowflake_datetime(post_id: str) -> datetime:
    """X/Twitter Snowflake ID 的高位保存自 2010-11-04 起的毫秒时间。"""

    value = int(post_id)
    milliseconds = (value >> 22) + TWITTER_EPOCH_MS
    return datetime.fromtimestamp(milliseconds / 1000, tz=timezone.utc)


def clean_article_text(raw_text: str, handle: str) -> str:
    """从文章可见文本中去掉账号名、时间和互动按钮等界面噪声。"""

    lines = [" ".join(line.split()) for line in raw_text.splitlines() if line.strip()]
    output: list[str] = []
    passed_time = False
    for line in lines:
        lowered = line.casefold()
        if lowered in {handle.casefold(), f"@{handle}".casefold()}:
            continue
        if TIME_LABEL_RE.match(line):
            passed_time = True
            continue
        if lowered in UI_LINES or re.fullmatch(r"\d+(?:[.,]\d+)?[万千kKmM]?", line):
            if output and lowered in {"reply", "回复"}:
                break
            continue
        if re.fullmatch(r"\d{1,2}:\d{2}", line):
            continue
        if passed_time:
            output.append(line)
    if not output:
        output = [line for line in lines if line.casefold() not in UI_LINES][3:]
    return " ".join(output)[:500]


def parse_article_records(
    handle: str,
    records: list[dict[str, str]],
) -> list[XPost]:
    posts: dict[str, XPost] = {}
    for record in records:
        path = record.get("href", "")
        match = STATUS_PATH_RE.match(path)
        if not match or match.group(1).casefold() != handle.casefold():
            continue
        post_id = match.group(2)
        try:
            published_at = snowflake_datetime(post_id)
        except (ValueError, OSError, OverflowError):
            continue
        posts.setdefault(
            post_id,
            XPost(
                handle=handle,
                post_id=post_id,
                url=f"https://x.com/{handle}/status/{post_id}",
                published_at=published_at,
                text=clean_article_text(record.get("raw_text", ""), handle),
            ),
        )
    return sorted(posts.values(), key=lambda post: post.published_at, reverse=True)


def load_accounts(path: Path | None = None) -> list[dict[str, Any]]:
    return load_x_accounts(path)


def _launch_context(playwright, headless: bool) -> BrowserContext:
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    options = {
        "user_data_dir": str(PROFILE_DIR),
        "headless": headless,
        "locale": "en-US",
        "viewport": {"width": 1440, "height": 1000},
        "args": ["--disable-blink-features=AutomationControlled"],
    }
    try:
        context = playwright.chromium.launch_persistent_context(channel="chrome", **options)
    except PlaywrightError:
        context = playwright.chromium.launch_persistent_context(**options)

    # 账号扫描只需要文字和链接。跳过图片、字体和视频可以显著减少 X 页面加载量。
    context.route(
        "**/*",
        lambda route: route.abort()
        if route.request.resource_type in {"image", "media", "font"}
        else route.continue_(),
    )
    return context


ARTICLE_EXTRACTOR = r"""
(articles, handle) => articles.map((article) => {
  const wanted = handle.toLowerCase();
  const anchor = Array.from(article.querySelectorAll('a[href*="/status/"]')).find((link) => {
    const href = link.getAttribute('href') || '';
    const match = href.match(/^\/([^/]+)\/status\/(\d+)$/i);
    return match && match[1].toLowerCase() === wanted;
  });
  return anchor ? {
    href: anchor.getAttribute('href') || '',
    raw_text: article.innerText || ''
  } : null;
}).filter(Boolean)
"""


def navigate_account(page, handle: str) -> None:
    """Preserve the document HTTP status when Chromium raises during navigation."""
    document_status = None

    def response_seen(response):
        nonlocal document_status
        if response.request.resource_type == 'document' and response.url.startswith('https://x.com/'):
            document_status = response.status

    page.on('response', response_seen)
    try:
        try:
            response = page.goto(f'https://x.com/{handle}', wait_until='domcontentloaded', timeout=30_000)
            if response is not None:
                document_status = response.status
        except PlaywrightTimeoutError:
            # A readable timeline may already exist even if navigation timed out.
            pass
        except PlaywrightError as exc:
            if document_status is None:
                raise RuntimeError(f'X 导航失败（未收到文档响应）：{str(exc).splitlines()[0]}') from exc
            raise RuntimeError(f'X 页面 HTTP {document_status}；请检查扫描浏览器的访问限制或登录状态') from exc
        if document_status is not None and document_status >= 400:
            raise RuntimeError(f'X 页面 HTTP {document_status}；未读取帖子，不能判定为无更新')
        if '/i/flow/login' in page.url or '/account/access' in page.url:
            raise RuntimeError('X 扫描浏览器需要登录或账号验证，请在其窗口完成后重新扫描')
    finally:
        page.remove_listener('response', response_seen)


def scan_account(
    page,
    account: dict[str, Any],
    cutoff: datetime,
    max_scrolls: int = 6,
    window_end: datetime | None = None,
) -> XAccountResult:
    handle = str(account["handle"])
    result = XAccountResult(
        order=int(account["order"]),
        category=str(account["category"]),
        company=str(account["company"]),
        handle=handle,
        importance=str(account["importance"]),
        status="未能确认",
    )
    try:
        navigate_account(page, handle)
        page.wait_for_selector("article", timeout=10_000)
        collected: dict[str, XPost] = {}
        previous_count = -1
        stable_rounds = 0
        for _ in range(max_scrolls):
            records = page.locator("article").evaluate_all(ARTICLE_EXTRACTOR, handle)
            for post in parse_article_records(handle, records):
                collected[post.post_id] = post

            non_recent = [post for post in collected.values() if post.published_at < cutoff]
            if len(non_recent) >= 3:
                break
            if len(collected) == previous_count:
                stable_rounds += 1
            else:
                stable_rounds = 0
            if stable_rounds >= 2:
                break
            previous_count = len(collected)
            page.mouse.wheel(0, 2500)
            page.wait_for_timeout(650)

        if not collected:
            raise RuntimeError("页面打开成功，但没有找到该账号的公开帖子；可能需要登录或触发了限流")
        result.posts = sorted(
            (post for post in collected.values() if cutoff <= post.published_at <= (window_end or datetime.now(timezone.utc))),
            key=lambda post: post.published_at,
            reverse=True,
        )
        result.status = "是" if result.posts else "否"
    except Exception as exc:
        result.error = str(exc).splitlines()[0][:300]
    return result


def scan_accounts(
    accounts: list[dict[str, Any]],
    hours: int = 24,
    headless: bool = False,
    progress: Callable[[int, int, XAccountResult], None] | None = None,
    window_end: datetime | None = None,
) -> list[XAccountResult]:
    """Collect posts in ``[window_end - hours, window_end]`` (``window_end`` defaults to now).

    A past ``window_end`` (scan of a given date) means newer posts sit on top of the timeline,
    so each extra day back gets a few more scrolls to reach the window.
    """
    now = datetime.now(timezone.utc)
    end = min(window_end, now) if window_end else now
    cutoff = end - timedelta(hours=hours)
    days_back = max(0.0, (now - end).total_seconds() / 86400)
    max_scrolls = min(40, 6 + math.ceil(days_back * 4))
    results: list[XAccountResult] = []
    with sync_playwright() as playwright:
        context = _launch_context(playwright, headless)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            for index, account in enumerate(accounts, start=1):
                result = scan_account(page, account, cutoff, max_scrolls=max_scrolls, window_end=end)
                results.append(result)
                if progress:
                    progress(index, len(accounts), result)
        finally:
            context.close()
    return results


def _escape(value: str) -> str:
    return " ".join(value.replace("|", "\\|").split())


def build_markdown(results: list[XAccountResult], hours: int, generated_at: datetime) -> str:
    lines = [
        f"# X账号最近{hours}小时更新",
        "",
        f"扫描时间：{generated_at.astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')}",
        f"账号数量：{len(results)}",
        "",
        "| 序号 | 层级/类型 | 公司/来源 | X账号 | 24h内是否更新 | 发布时间 | 帖子链接 | 内容摘录 |",
        "| ---: | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for result in results:
        account_url = f"https://x.com/{result.handle}"
        if result.posts:
            times = "<br>".join(post.published_at.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z") for post in result.posts)
            links = "<br>".join(f"[帖子{index}]({post.url})" for index, post in enumerate(result.posts, start=1))
            excerpts = "<br>".join(_escape(post.text or "（未提取到正文）") for post in result.posts)
        else:
            times = "—"
            links = f"[@{result.handle}]({account_url})"
            excerpts = _escape(result.error) if result.error else "—"
        lines.append(
            f"| {result.order} | {_escape(result.category)} | {_escape(result.company)} | "
            f"[@{result.handle}]({account_url}) | {result.status} | {times} | {links} | {excerpts} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="抓取配置中 X 账号最近24小时公开帖子")
    parser.add_argument("--hours", type=int, default=24, help="检查窗口，默认24小时")
    parser.add_argument("--headless", action="store_true", help="后台运行浏览器；首次建议不加此参数")
    parser.add_argument("--limit", type=int, default=0, help="只检查前N个账号，用于测试")
    parser.add_argument("--accounts", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.hours <= 0:
        parser.error("--hours 必须大于0")

    accounts = load_accounts(args.accounts)
    if args.limit > 0:
        accounts = accounts[: args.limit]

    def show_progress(index: int, total: int, result: XAccountResult) -> None:
        print(f"[{index}/{total}] @{result.handle}: {result.status}（{len(result.posts)}条）", flush=True)

    try:
        results = scan_accounts(accounts, args.hours, args.headless, show_progress)
    except PlaywrightError as exc:
        print(f"无法启动浏览器：{str(exc).splitlines()[0]}", file=sys.stderr)
        print("请确认电脑已安装 Google Chrome；或执行 playwright install chromium。", file=sys.stderr)
        return 2

    now = datetime.now().astimezone()
    markdown = build_markdown(results, args.hours, now)
    output = args.output or ROOT / "reports" / f"x-{now.strftime('%Y-%m-%d-%H%M%S')}.md"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(markdown, encoding="utf-8")
    print(f"报告已保存：{output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
