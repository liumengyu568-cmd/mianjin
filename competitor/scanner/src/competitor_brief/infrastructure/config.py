"""Load and validate monitored-source configuration files."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from competitor_brief.infrastructure.paths import CONFIG_DIR, PROJECT_ROOT, preferred_path


def load_websites(path: Path | None = None) -> list[dict[str, Any]]:
    source_path = path or preferred_path(
        CONFIG_DIR / "websites.json", PROJECT_ROOT / "sources.json"
    )
    value = json.loads(source_path.read_text(encoding="utf-8"))
    if not isinstance(value, list):
        raise ValueError("sources.json 必须是数组")
    required = {"id", "name", "type", "url"}
    for source in value:
        missing = required - set(source)
        if missing:
            raise ValueError(f"网站来源配置缺少字段：{sorted(missing)}")
    return value


def load_x_accounts(path: Path | None = None) -> list[dict[str, Any]]:
    accounts_path = path or preferred_path(
        CONFIG_DIR / "x_accounts.json", PROJECT_ROOT / "x_accounts.json"
    )
    value = json.loads(accounts_path.read_text(encoding="utf-8"))
    if not isinstance(value, list):
        raise ValueError("x_accounts.json 必须是数组")
    required = {"order", "category", "company", "handle", "importance"}
    for account in value:
        missing = required - set(account)
        if missing:
            raise ValueError(f"X账号配置缺少字段：{sorted(missing)}")
    return sorted(value, key=lambda account: int(account["order"]))


def load_wechat_accounts(path: Path | None = None) -> list[dict[str, str]]:
    accounts_path = path or preferred_path(
        CONFIG_DIR / "wechat_accounts.json", PROJECT_ROOT / "wechat_accounts.json"
    )
    value = json.loads(accounts_path.read_text(encoding="utf-8"))
    if not isinstance(value, list):
        raise ValueError("wechat_accounts.json 必须是数组")
    required = {"source_id", "account_name", "website_name", "source_url"}
    accounts: list[dict[str, str]] = []
    for index, item in enumerate(value, start=1):
        if not isinstance(item, dict) or not required.issubset(item):
            raise ValueError(f"wechat_accounts.json 第 {index} 项缺少必要字段")
        accounts.append({key: str(item[key]) for key in item})
    return accounts
