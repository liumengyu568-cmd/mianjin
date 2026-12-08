"""Orchestrate website, X, and article scans without UI dependencies."""

from __future__ import annotations

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime, time as day_time, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable
from zoneinfo import ZoneInfo

from competitor_brief.collectors import registry
from competitor_brief.collectors.social.x import scan_accounts
from competitor_brief.collectors.web.article import fetch_article
from competitor_brief.infrastructure.paths import WORKSPACE_ROOT

from .exporter import build_document, run_dir_name, write_document


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BEIJING = ZoneInfo("Asia/Shanghai")


@dataclass(frozen=True)
class ScanArtifact:
    output_path: Path
    document: dict[str, Any]
    elapsed_seconds: float


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def load_source_configs(project_root: Path = PROJECT_ROOT) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    websites = _read_json(project_root / "config" / "websites.json")
    accounts = _read_json(project_root / "config" / "x_accounts.json")
    return websites, sorted(accounts, key=lambda value: int(value["order"]))


def workspace_dirs(project_root: Path = PROJECT_ROOT, workspace_root: Path | None = None) -> tuple[Path, Path]:
    """Return ``(state_dir, runs_dir)``.

    The installed scanner writes into the shared agent workspace (``state/`` and ``runs/``
    next to the scanner directory). A custom ``project_root`` (tests, sandboxes) keeps its
    data under that root so it never touches the real workspace.
    """

    if workspace_root is None:
        same = project_root.resolve() == PROJECT_ROOT.resolve()
        workspace_root = WORKSPACE_ROOT if same else project_root
    return workspace_root / "state", workspace_root / "runs"


def _load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"version": 1, "sources": {}}
    try:
        value = _read_json(path)
    except (OSError, json.JSONDecodeError):
        return {"version": 1, "sources": {}}
    if not isinstance(value, dict) or not isinstance(value.get("sources"), dict):
        return {"version": 1, "sources": {}}
    return value


def _atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _scan_websites_default(
    sources: list[dict[str, Any]],
    state: dict[str, Any],
    *,
    hours: int,
    baseline: bool,
    now: datetime,
) -> tuple[list[Any], dict[str, Any]]:
    previous = dict(state.get("sources", {}))
    next_state = {"version": 1, "updated_at": now.isoformat(), "sources": dict(previous)}
    results: list[Any | None] = [None] * len(sources)

    def scan(index: int, source: dict[str, Any]) -> tuple[int, Any, dict[str, Any]]:
        result, source_state = registry.scan_source(
            source,
            previous.get(source["id"]),
            now,
            hours,
            baseline,
        )
        return index, result, source_state

    workers = max(1, min(8, len(sources)))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(scan, index, source) for index, source in enumerate(sources)]
        for future in as_completed(futures):
            index, result, source_state = future.result()
            results[index] = result
            next_state["sources"][sources[index]["id"]] = source_state
    return [result for result in results if result is not None], next_state


def day_window(target: date, now: datetime) -> tuple[datetime, datetime]:
    """Beijing-time window for one calendar day; today's window ends now."""

    start = datetime.combine(target, day_time.min, tzinfo=BEIJING)
    current = now.astimezone(BEIJING)
    if start >= current:
        raise ValueError(f"{target.isoformat()} 还没开始，不能扫描未来的日期")
    return start, min(start + timedelta(days=1), current)


def published_on(value: Any, target: date) -> bool:
    """True when ``value`` (datetime or ISO string) falls on ``target`` in Beijing time.

    Date-only timestamps are stored as UTC midnight, i.e. 08:00 Beijing on the same date,
    so they land on the right day too.
    """

    if not value:
        return False
    try:
        moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return False
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(BEIJING).date() == target


def _run_in_worker_thread(function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run ``function`` on a fresh thread and return its result (exceptions propagate).

    The X collector uses Playwright's sync API, which refuses to start on a thread that has a
    running asyncio loop. FastMCP calls tool functions on its event-loop thread, so calling the
    collector directly made every X account fail under Pi ("Playwright Sync API inside the
    asyncio loop") while CLI runs worked. Website collectors already run in thread pools.
    """

    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="x-scan") as executor:
        return executor.submit(function, *args, **kwargs).result()


def _failed_article(url: str, error: Exception) -> SimpleNamespace:
    return SimpleNamespace(
        original_text="",
        extraction_status="failed",
        extraction_method="",
        fetched_at="",
        error=str(error).splitlines()[0][:300],
    )


def _fetch_web_content(
    pending: list[dict[str, Any]],
    fetcher: Callable[[str], Any],
) -> list[dict[str, Any]]:
    if not pending:
        return []
    records: list[dict[str, Any] | None] = [None] * len(pending)
    workers = max(1, min(4, len(pending)))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(fetcher, item["url"]): index
            for index, item in enumerate(pending)
        }
        for future in as_completed(futures):
            index = futures[future]
            item = dict(pending[index])
            try:
                article = future.result()
            except Exception as exc:
                article = _failed_article(item["url"], exc)
            item.update(
                {
                    "page_content": str(getattr(article, "original_text", "") or ""),
                    "content_status": str(getattr(article, "extraction_status", "failed") or "failed"),
                    "extraction_method": str(getattr(article, "extraction_method", "") or ""),
                    "fetched_at": str(getattr(article, "fetched_at", "") or ""),
                    "error": getattr(article, "error", None),
                }
            )
            records[index] = item
    return [record for record in records if record is not None]


def _website_source(result: Any) -> dict[str, Any]:
    return {
        "source_id": str(result.source_id),
        "source_name": str(result.website_name),
        "source_url": str(result.source_url),
        "source_type": "website",
        "status": str(result.status),
        "error": result.error,
    }


def _x_source(result: Any) -> dict[str, Any]:
    return {
        "source_id": f"x-{str(result.handle).casefold()}",
        "source_name": f"{result.company} · X @{result.handle}",
        "source_url": f"https://x.com/{result.handle}",
        "source_type": "x",
        "status": str(result.status),
        "error": result.error or None,
    }


def _failed_x_sources(accounts: list[dict[str, Any]], error: Exception) -> list[dict[str, Any]]:
    message = str(error).splitlines()[0][:300]
    return [
        {
            "source_id": f"x-{str(account['handle']).casefold()}",
            "source_name": f"{account['company']} · X @{account['handle']}",
            "source_url": f"https://x.com/{account['handle']}",
            "source_type": "x",
            "status": "未能确认",
            "error": message,
        }
        for account in accounts
    ]


def run_scan(
    hours: int = 24,
    *,
    x_headless: bool = False,
    project_root: Path = PROJECT_ROOT,
    workspace_root: Path | None = None,
    commit_state: bool = True,
    target_date: date | None = None,
    _websites: list[dict[str, Any]] | None = None,
    _x_accounts: list[dict[str, Any]] | None = None,
    _scan_websites: Callable[..., tuple[list[Any], dict[str, Any]]] | None = None,
    _scan_x: Callable[..., list[Any]] | None = None,
    _fetch_article: Callable[[str], Any] | None = None,
    _now: Callable[[], datetime] | None = None,
) -> ScanArtifact:
    """Scan all configured sources and persist one self-contained JSON artifact.

    ``commit_state=False`` leaves ``state/state.json`` untouched and writes the new baseline
    to ``<run dir>/state.next.json``; the orchestrator commits it with :func:`commit_run_state`
    once the run is finalized, so an abandoned run does not swallow that day's updates.

    ``target_date`` scans one past calendar day (Beijing time) instead of the last ``hours``:
    only items published that day are kept, and the shared baseline is neither read nor
    updated, so a backfill never hides updates from the regular daily scan.
    """

    if not 1 <= hours <= 168:
        raise ValueError("hours 必须在1到168之间")
    started_at = time.monotonic()
    if _websites is None or _x_accounts is None:
        configured_websites, configured_accounts = load_source_configs(project_root)
        websites = configured_websites if _websites is None else _websites
        accounts = configured_accounts if _x_accounts is None else _x_accounts
    else:
        websites, accounts = _websites, _x_accounts

    now = (_now or (lambda: datetime.now(BEIJING)))()
    window: tuple[datetime, datetime] | None = None
    if target_date is not None:
        window = day_window(target_date, now)
        hours = 24
    state_dir, runs_dir = workspace_dirs(project_root, workspace_root)
    state_path = state_dir / "state.json"
    website_scanner = _scan_websites or _scan_websites_default
    website_results, next_state = website_scanner(
        websites,
        _load_state(state_path) if window is None else {"version": 1, "sources": {}},
        hours=hours,
        baseline=False,
        now=now if window is None else window[1],
    )
    if commit_state and window is None:
        _atomic_json(state_path, next_state)

    sources = [_website_source(result) for result in website_results]
    pending_web_items: list[dict[str, Any]] = []
    for result in website_results:
        if result.status != "是":
            continue
        for update in result.updates:
            if target_date is not None and not published_on(update.published_at, target_date):
                continue
            pending_web_items.append(
                {
                    "source_id": str(result.source_id),
                    "source_name": str(result.website_name),
                    "source_type": "website",
                    "title": str(update.title or "未命名更新"),
                    "url": str(update.url),
                    "published_at": update.published_at,
                    "time_evidence": str(update.time_evidence or ""),
                }
            )

    x_scanner = _scan_x or scan_accounts
    try:
        x_kwargs: dict[str, Any] = {"hours": hours, "headless": x_headless}
        if window is not None:
            x_kwargs["window_end"] = window[1]
        x_results = _run_in_worker_thread(x_scanner, accounts, **x_kwargs)
    except Exception as exc:
        x_results = []
        sources.extend(_failed_x_sources(accounts, exc))
    else:
        sources.extend(_x_source(result) for result in x_results)

    items = _fetch_web_content(pending_web_items, _fetch_article or fetch_article)
    for result in x_results:
        if result.status != "是":
            continue
        for post in result.posts:
            text = str(post.text or "")
            published = post.published_at
            if target_date is not None and not published_on(published, target_date):
                continue
            items.append(
                {
                    "source_id": f"x-{str(result.handle).casefold()}",
                    "source_name": f"{result.company} · X @{result.handle}",
                    "source_type": "x",
                    "title": text or f"@{result.handle} 发布了新帖子",
                    "url": str(post.url),
                    "published_at": published.isoformat() if hasattr(published, "isoformat") else str(published),
                    "time_evidence": "由 X 帖子 Snowflake ID 还原",
                    "page_content": text,
                    "content_status": "success" if text else "failed",
                    "extraction_method": "x-post",
                    "fetched_at": now.isoformat(),
                    "error": None if text else "X 帖子没有可用文字",
                }
            )

    document = build_document(hours=hours, generated_at=now, sources=sources, items=items)
    if window is not None:
        document["target_date"] = target_date.isoformat()
        document["window_start"] = window[0].isoformat()
        document["window_end"] = window[1].isoformat()
    run_dir = runs_dir / run_dir_name(document)
    output_path = write_document(document, run_dir, filename="scan.json")
    if window is None:
        if not commit_state:
            _atomic_json(run_dir / PENDING_STATE_NAME, next_state)
        _atomic_json(state_dir / "latest_scan.json", document)
    return ScanArtifact(output_path, document, time.monotonic() - started_at)


PENDING_STATE_NAME = "state.next.json"


def commit_run_state(
    run_dir: Path,
    *,
    project_root: Path = PROJECT_ROOT,
    workspace_root: Path | None = None,
) -> Path:
    """Promote ``<run dir>/state.next.json`` to the shared scan baseline and return its path."""

    pending = run_dir / PENDING_STATE_NAME
    if not pending.exists():
        raise FileNotFoundError(f"{pending} 不存在：该运行的扫描状态已提交，或扫描时未延迟提交")
    state_path = workspace_dirs(project_root, workspace_root)[0] / "state.json"
    _atomic_json(state_path, _read_json(pending))
    pending.unlink()
    return state_path


def initialize_baseline(
    *,
    hours: int = 24,
    project_root: Path = PROJECT_ROOT,
    workspace_root: Path | None = None,
) -> dict[str, Any]:
    if not 1 <= hours <= 168:
        raise ValueError("hours 必须在1到168之间")
    websites, _ = load_source_configs(project_root)
    now = datetime.now(BEIJING)
    state_path = workspace_dirs(project_root, workspace_root)[0] / "state.json"
    results, next_state = _scan_websites_default(
        websites,
        _load_state(state_path),
        hours=hours,
        baseline=True,
        now=now,
    )
    _atomic_json(state_path, next_state)
    return {
        "initialized": True,
        "generated_at": now.isoformat(),
        "website_count": len(results),
        "unconfirmed_count": sum(result.status == "未能确认" for result in results),
    }
