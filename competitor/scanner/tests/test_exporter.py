from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from competitor_scan_tool.exporter import build_document, write_document


def source(source_id: str, name: str, status: str = "是") -> dict:
    return {
        "source_id": source_id,
        "source_name": name,
        "source_url": f"https://example.test/{source_id}",
        "source_type": "website",
        "status": status,
        "error": None,
    }


def item(source_id: str, url: str, *, content_status: str = "success") -> dict:
    return {
        "source_id": source_id,
        "source_name": source_id,
        "source_type": "website",
        "title": "Product update",
        "url": url,
        "published_at": "2026-11-04T01:00:00+00:00",
        "time_evidence": "feed timestamp",
        "page_content": "Full page body" if content_status == "success" else "",
        "content_status": content_status,
        "extraction_method": "trafilatura" if content_status == "success" else "",
        "fetched_at": "2026-11-04T02:00:00+00:00",
        "error": None if content_status == "success" else "blocked",
    }


class ExporterTests(unittest.TestCase):
    def test_build_document_has_stable_schema_and_summary(self):
        document = build_document(
            hours=24,
            generated_at=datetime(2026, 11, 4, 10, tzinfo=timezone.utc),
            sources=[source("web", "Website"), source("x-demo", "Demo X", "未能确认")],
            items=[item("web", "https://example.test/post")],
        )

        self.assertEqual(document["schema_version"], 1)
        self.assertEqual(document["window_hours"], 24)
        self.assertEqual(document["summary"], {
            "source_count": 2,
            "updated_source_count": 1,
            "no_update_source_count": 0,
            "unconfirmed_source_count": 1,
            "item_count": 1,
            "content_success_count": 1,
            "content_failed_count": 0,
        })
        self.assertEqual(document["items"][0]["url"], "https://example.test/post")
        self.assertEqual(document["unconfirmed_sources"][0]["source_id"], "x-demo")

    def test_duplicate_urls_are_exported_once_and_keep_all_source_ids(self):
        document = build_document(
            hours=72,
            generated_at=datetime(2026, 11, 4, 10, tzinfo=timezone.utc),
            sources=[source("web-a", "A"), source("web-b", "B")],
            items=[
                item("web-a", "https://example.test/post?utm_source=x"),
                item("web-b", "https://example.test/post"),
            ],
        )

        self.assertEqual(len(document["items"]), 1)
        self.assertEqual(document["items"][0]["source_ids"], ["web-a", "web-b"])

    def test_failed_content_still_preserves_url_and_error(self):
        document = build_document(
            hours=24,
            generated_at=datetime(2026, 11, 4, 10, tzinfo=timezone.utc),
            sources=[source("web", "Website")],
            items=[item("web", "https://example.test/blocked", content_status="failed")],
        )

        exported = document["items"][0]
        self.assertEqual(exported["url"], "https://example.test/blocked")
        self.assertEqual(exported["page_content"], "")
        self.assertEqual(exported["content_status"], "failed")
        self.assertEqual(exported["error"], "blocked")

    def test_write_document_creates_valid_json_without_temp_file(self):
        document = build_document(
            hours=24,
            generated_at=datetime(2026, 11, 4, 10, tzinfo=timezone.utc),
            sources=[source("web", "Website")],
            items=[item("web", "https://example.test/post")],
        )
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory)
            path = write_document(document, output_dir)

            self.assertTrue(path.exists())
            self.assertEqual(path.suffix, ".json")
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), document)
            self.assertEqual(list(output_dir.glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
