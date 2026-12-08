"""Build and atomically persist the public scan JSON contract."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


TRACKING_QUERY_KEYS = {
    "fbclid",
    "gclid",
    "ref",
    "source",
    "utm_campaign",
    "utm_content",
    "utm_medium",
    "utm_source",
    "utm_term",
}


def canonicalize_url(url: str) -> str:
    parsed = urlsplit(url.strip())
    query = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.casefold() not in TRACKING_QUERY_KEYS
    ]
    path = parsed.path.rstrip("/") or "/"
    return urlunsplit(
        (parsed.scheme.casefold(), parsed.netloc.casefold(), path, urlencode(query), "")
    )


def _deduplicate_items(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    by_url: dict[str, dict[str, Any]] = {}
    for raw in items:
        value = dict(raw)
        canonical = canonicalize_url(str(value["url"]))
        source_id = str(value["source_id"])
        if canonical not in by_url:
            value["canonical_url"] = canonical
            value["source_ids"] = [source_id]
            by_url[canonical] = value
            continue
        existing = by_url[canonical]
        if source_id not in existing["source_ids"]:
            existing["source_ids"].append(source_id)
        if (
            existing.get("content_status") not in {"success", "partial"}
            and value.get("content_status") in {"success", "partial"}
        ):
            preserved_ids = existing["source_ids"]
            existing.clear()
            existing.update(value)
            existing["canonical_url"] = canonical
            existing["source_ids"] = preserved_ids
    return list(by_url.values())


def build_document(
    *,
    hours: int,
    generated_at: datetime,
    sources: list[dict[str, Any]],
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    """Return the versioned, self-contained JSON document for one scan."""

    deduplicated = _deduplicate_items(items)
    timestamp = generated_at.isoformat()
    digest = hashlib.sha256(
        f"{timestamp}|{hours}|{len(sources)}|{len(deduplicated)}".encode("utf-8")
    ).hexdigest()[:12]
    successful = sum(
        item.get("content_status") in {"success", "partial"}
        for item in deduplicated
    )
    return {
        "schema_version": 1,
        "scan_id": f"scan-{generated_at.strftime('%Y%m%dT%H%M%S')}-{digest}",
        "generated_at": timestamp,
        "window_hours": hours,
        "summary": {
            "source_count": len(sources),
            "updated_source_count": sum(source.get("status") == "是" for source in sources),
            "no_update_source_count": sum(source.get("status") == "否" for source in sources),
            "unconfirmed_source_count": sum(
                source.get("status") == "未能确认" for source in sources
            ),
            "item_count": len(deduplicated),
            "content_success_count": successful,
            "content_failed_count": len(deduplicated) - successful,
        },
        "sources": sources,
        "items": deduplicated,
        "unconfirmed_sources": [
            source for source in sources if source.get("status") == "未能确认"
        ],
    }


def run_dir_name(document: dict[str, Any]) -> str:
    """Directory name for one run: ``<YYYY-MM-DD>_<scan hash>``, e.g. ``2026-11-06_deb1e72a9a19``.

    A scan of a given date (``target_date``) is named after that date, not the day it ran.
    """

    day = document.get("target_date") or str(document["generated_at"])[:10]
    return f"{day}_{str(document['scan_id']).rsplit('-', 1)[-1]}"


def write_document(document: dict[str, Any], output_dir: Path, filename: str | None = None) -> Path:
    """Write one scan document with atomic replace and return its final path."""

    output_dir.mkdir(parents=True, exist_ok=True)
    filename = filename or f"{document['scan_id']}-{document['window_hours']}h.json"
    destination = output_dir / filename
    temporary = output_dir / f".{filename}.tmp"
    try:
        temporary.write_text(
            json.dumps(document, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(temporary, destination)
    finally:
        if temporary.exists():
            temporary.unlink()
    return destination
