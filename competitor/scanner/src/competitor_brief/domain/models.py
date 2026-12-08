"""Project-wide result models."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ArticleContent:
    url: str
    canonical_url: str
    original_text: str = ""
    translated_text: str = ""
    original_summary: str = ""
    translated_summary: str = ""
    source_language: str = ""
    extraction_status: str = "pending"
    translation_status: str = "pending"
    extraction_method: str = ""
    content_hash: str = ""
    translation_provider: str = ""
    translation_version: int = 1
    fetched_at: str = ""
    error: str | None = None


@dataclass
class UpdateItem:
    title: str
    url: str
    published_at: str | None = None
    time_evidence: str = ""


@dataclass
class ScanResult:
    source_id: str
    website_name: str
    source_url: str
    status: str
    updates: list[UpdateItem] = field(default_factory=list)
    error: str | None = None
