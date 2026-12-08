"""Minimal Playwright reads for public pages that require JavaScript."""

from __future__ import annotations

from playwright.sync_api import Error as PlaywrightError, sync_playwright


def _launch_browser(playwright):
    try:
        return playwright.chromium.launch(channel="chrome", headless=True)
    except PlaywrightError:
        return playwright.chromium.launch(headless=True)


def collect_rendered_links(
    url: str,
    path_contains: str,
    wait_ms: int = 6_000,
    limit: int = 20,
) -> dict[str, str]:
    with sync_playwright() as playwright:
        browser = _launch_browser(playwright)
        try:
            page = browser.new_page(locale="en-US", viewport={"width": 1440, "height": 1000})
            page.goto(url, wait_until="domcontentloaded", timeout=45_000)
            page.wait_for_timeout(wait_ms)
            values = page.locator("a[href]").evaluate_all(
                """
                (anchors, wanted) => anchors.map((anchor) => ({
                  title: (anchor.innerText || anchor.textContent || '').trim(),
                  url: anchor.href || ''
                })).filter((item) => item.title && item.url.includes(wanted))
                """,
                path_contains,
            )
        finally:
            browser.close()
    links: dict[str, str] = {}
    for value in values:
        title = " ".join(str(value.get("title", "")).split())
        link = str(value.get("url", ""))
        if title and link:
            links.setdefault(link, title[:180])
        if len(links) >= limit:
            break
    return links


def render_page_html(url: str, wait_ms: int = 6_000) -> str:
    with sync_playwright() as playwright:
        browser = _launch_browser(playwright)
        try:
            page = browser.new_page(locale="en-US", viewport={"width": 1440, "height": 1000})
            page.goto(url, wait_until="domcontentloaded", timeout=45_000)
            page.wait_for_timeout(wait_ms)
            return page.content()
        finally:
            browser.close()


def collect_youtube_videos(
    url: str, wait_ms: int = 6_000, limit: int = 30
) -> list[dict[str, str]]:
    with sync_playwright() as playwright:
        browser = _launch_browser(playwright)
        try:
            page = browser.new_page(locale="en-US", viewport={"width": 1440, "height": 1000})
            page.goto(url, wait_until="domcontentloaded", timeout=45_000)
            page.wait_for_timeout(wait_ms)
            cards = page.locator(
                "ytd-rich-item-renderer, ytd-grid-video-renderer"
            ).evaluate_all(
                """
                (items) => items.map((card) => {
                  const anchor = card.querySelector('a#video-title-link, a#video-title, a[href*="/watch?v="]');
                  const metadata = card.querySelector('#metadata-line');
                  return anchor ? {
                    title: (anchor.getAttribute('title') || anchor.textContent || '').trim(),
                    url: anchor.href || '',
                    time: (metadata ? metadata.innerText : card.innerText || '').trim()
                  } : null;
                }).filter(Boolean)
                """
            )
        finally:
            browser.close()
    values: list[dict[str, str]] = []
    seen: set[str] = set()
    for card in cards:
        link = str(card.get("url", ""))
        if not link or link in seen:
            continue
        seen.add(link)
        values.append(
            {
                "title": " ".join(str(card.get("title", "")).split())[:180]
                or "未命名视频",
                "url": link,
                "time": " ".join(str(card.get("time", "")).split()),
            }
        )
        if len(values) >= limit:
            break
    return values
