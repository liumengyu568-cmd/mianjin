"""Persist extracted article content separately from scan-run compatibility data."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, fields
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from competitor_brief.domain.models import ArticleContent
from competitor_brief.infrastructure.paths import CONTENT_ARTICLES_DIR
from competitor_brief.infrastructure.persistence.atomic import safe_write_text


SCHEMA_VERSION = 1
TRACKING_PARAMETERS = {
    "fbclid",
    "gclid",
    "utm_campaign",
    "utm_content",
    "utm_medium",
    "utm_source",
    "utm_term",
}
ARTICLE_FIELDS = {item.name for item in fields(ArticleContent)}


def canonicalize_url(url: str) -> str:
    parsed = urlsplit(str(url).strip())
    if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("article URL must use http or https")
    hostname = parsed.hostname.casefold()
    port = f":{parsed.port}" if parsed.port else ""
    netloc = f"{hostname}{port}"
    if parsed.username:
        credentials = parsed.username
        if parsed.password:
            credentials += f":{parsed.password}"
        netloc = f"{credentials}@{netloc}"
    path = parsed.path or "/"
    if path != "/":
        path = path.rstrip("/")
    query = urlencode(
        sorted(
            (key, value)
            for key, value in parse_qsl(parsed.query, keep_blank_values=True)
            if key.casefold() not in TRACKING_PARAMETERS
        ),
        doseq=True,
    )
    return urlunsplit((parsed.scheme.casefold(), netloc, path, query, ""))


def content_key(url: str) -> str:
    canonical = canonicalize_url(url)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


def load_content(
    url: str,
    root: Path = CONTENT_ARTICLES_DIR,
) -> ArticleContent | None:
    try:
        path = root / f"{content_key(url)}.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or payload.get("schema_version") != SCHEMA_VERSION:
            return None
        values = {key: value for key, value in payload.items() if key in ARTICLE_FIELDS}
        if not isinstance(values.get("url"), str) or not values["url"]:
            return None
        if not isinstance(values.get("canonical_url"), str) or not values["canonical_url"]:
            return None
        return ArticleContent(**values)
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        return None


def save_content(
    content: ArticleContent,
    root: Path = CONTENT_ARTICLES_DIR,
) -> Path:
    canonical = canonicalize_url(content.url)
    if not content.canonical_url:
        content.canonical_url = canonical
    else:
        canonicalize_url(content.canonical_url)
    payload = {"schema_version": SCHEMA_VERSION, **asdict(content)}
    path = root / f"{content_key(content.url)}.json"
    return safe_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2))
