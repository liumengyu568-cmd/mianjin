"""Dispatch one configured source to its collector."""

from __future__ import annotations

from competitor_brief.collectors.web.adapters import scan_site_adapter_source
from competitor_brief.collectors.web.browser import scan_browser_list_source
from competitor_brief.collectors.web.common import aware, utc_now
from competitor_brief.collectors.web.html import scan_fixed_source, scan_html_source
from competitor_brief.collectors.web.rss import scan_rss_source
from competitor_brief.collectors.web.youtube import scan_youtube_source
from competitor_brief.domain.models import ScanResult


def scan_source(source, source_state, now=None, hours=24, baseline=False):
    now = aware(now or utc_now())
    try:
        collectors = {
            "rss": scan_rss_source,
            "youtube": scan_youtube_source,
            "browser_list": scan_browser_list_source,
            "site_adapter": scan_site_adapter_source,
            "html_list": scan_html_source,
            "fixed_page": scan_fixed_source,
        }
        try:
            collector = collectors[source["type"]]
        except KeyError as exc:
            raise ValueError(f"不支持的来源类型：{source['type']}") from exc
        return collector(source, source_state, now, hours, baseline)
    except Exception as exc:
        result = ScanResult(
            source["id"],
            source["name"],
            source["url"],
            "未能确认",
            error=str(exc),
        )
        next_state = dict(source_state or {})
        next_state.update({"last_attempt_at": now.isoformat(), "last_error": str(exc)})
        return result, next_state
