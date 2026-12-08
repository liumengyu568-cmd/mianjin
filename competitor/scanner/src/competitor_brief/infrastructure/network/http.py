"""Shared HTTP behavior for website collectors."""

from __future__ import annotations

import requests


DEFAULT_TIMEOUT = 25
DEFAULT_HEADERS = {
    "User-Agent": "competitor-brief-mvp/0.1 (+local research)",
    "Accept": "text/html,application/xhtml+xml,application/xml,text/xml,application/rss+xml,*/*;q=0.8",
}


def fetch(url: str, timeout: int = DEFAULT_TIMEOUT) -> requests.Response:
    response = requests.get(url, timeout=timeout, headers=DEFAULT_HEADERS)
    response.raise_for_status()
    return response
