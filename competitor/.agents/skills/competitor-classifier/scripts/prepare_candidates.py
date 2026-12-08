"""Prepare a compact, deterministic classifier input from one scan JSON."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


TRACKING_KEYS = {
    "fbclid",
    "gclid",
    "utm_campaign",
    "utm_content",
    "utm_medium",
    "utm_source",
    "utm_term",
}

RECAP_RE = re.compile(
    r"weekly recap|this week in|roadmap updates|what launched last week",
    re.IGNORECASE,
)
THIRD_PARTY_RE = re.compile(r"\bis now (available|live) in\b", re.IGNORECASE)
EVENT_RE = re.compile(
    r"\b(join us|booth|keynote|live ?stream|meetup|webinar|platinum sponsor)\b",
    re.IGNORECASE,
)
PR_RE = re.compile(
    r"gartner|magic quadrant|we'?re (still )?hiring|heritage month|opens? (an |our )?office",
    re.IGNORECASE,
)


def canonicalize_url(url: str) -> str:
    parsed = urlsplit(str(url).strip())
    query = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.casefold() not in TRACKING_KEYS
    ]
    path = parsed.path.rstrip("/") or "/"
    return urlunsplit(
        (parsed.scheme.casefold(), parsed.netloc.casefold(), path, urlencode(query), "")
    )


def hard_filter(source: str, url: str, title: str) -> str | None:
    normalized_title = " ".join(title.split())
    if "/shorts/" in url:
        return "FORM"
    if re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?", normalized_title):
        return "FORM"
    if normalized_title.casefold() in {"news", "all news", "product"}:
        return "FORM"
    if "旧文" in source:
        return "FORM"
    if RECAP_RE.search(normalized_title):
        return "RCP"
    if THIRD_PARTY_RE.search(normalized_title) and not re.search(
        r"openai|anthropic|claude|gemini", source, re.IGNORECASE
    ):
        return "3RD"
    if EVENT_RE.search(normalized_title):
        return "EVT"
    if PR_RE.search(normalized_title):
        return "PR"
    if re.match(r"investing in\b", normalized_title, re.IGNORECASE):
        return "VC"
    return None


def _compact_text(value: Any, limit: int = 400) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", value).strip()[:limit]


def prepare_document(scan: dict[str, Any]) -> dict[str, Any]:
    items = scan.get("items")
    if not isinstance(items, list):
        raise ValueError("扫描 JSON 缺少 items 数组")

    candidates: list[dict[str, Any]] = []
    hard_dropped: list[dict[str, Any]] = []
    seen: set[str] = set()
    for source_index, raw in enumerate(items, start=1):
        if not isinstance(raw, dict) or not raw.get("url"):
            continue
        url = str(raw["url"])
        canonical = canonicalize_url(url)
        if canonical in seen:
            continue
        seen.add(canonical)
        source = str(raw.get("source_name") or raw.get("source_id") or "未知来源")
        title = " ".join(str(raw.get("title") or "未命名更新").split())
        candidate_id = f"c_{source_index:04d}"
        reason_code = hard_filter(source, url, title)
        if reason_code:
            hard_dropped.append(
                {
                    "candidate_id": candidate_id,
                    "url": url,
                    "title": title,
                    "reason_code": reason_code,
                }
            )
            continue
        candidates.append(
            {
                "candidate_id": candidate_id,
                "source_id": str(raw.get("source_id") or ""),
                "source": source,
                "source_type": str(raw.get("source_type") or ""),
                "title": title,
                "url": url,
                "published_at": raw.get("published_at"),
                "time_evidence": str(raw.get("time_evidence") or ""),
                "content_status": str(raw.get("content_status") or "pending"),
                "body_excerpt": _compact_text(raw.get("page_content"), 400),
                "content_error": raw.get("error"),
            }
        )

    return {
        "schema_version": 1,
        "scan_id": str(scan.get("scan_id") or ""),
        "source_json_generated_at": scan.get("generated_at"),
        "summary": {
            "input_item_count": len(items),
            "hard_dropped_count": len(hard_dropped),
            "candidate_count": len(candidates),
        },
        "hard_dropped": hard_dropped,
        "candidates": candidates,
    }


def default_output_path(input_path: Path) -> Path:
    # Run directories (runs/<date>_<id>/scan.json) use fixed file names.
    if input_path.name == "scan.json":
        return input_path.with_name("candidates.json")
    return input_path.with_name(f"{input_path.stem}-candidates.json")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="为竞对分类 Skill 生成紧凑候选 JSON")
    parser.add_argument("scan_json", type=Path)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)

    scan = json.loads(args.scan_json.read_text(encoding="utf-8"))
    result = prepare_document(scan)
    output = args.output or default_output_path(args.scan_json)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(output.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
