# Pi Competitor Scan Tool Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an independent MCP tool that scans 37 websites and 20 X accounts and writes updated URLs plus extracted page content to one JSON document.

**Architecture:** A small Python package owns orchestration, extraction, export, and MCP exposure. Existing proven collectors and source configuration are copied as vendored implementation details, while all UI, translation, writing, and reporting code is excluded.

**Tech Stack:** Python 3.11+, FastMCP, requests, BeautifulSoup, feedparser, Playwright, trafilatura, pytest.

**Spec:** `docs/superpowers/specs/2026-11-04-pi-scan-tool-design.md`

## Global Constraints

- Do not modify or import from `/Users/bytedance/Desktop/develop/competitor-brief-mvp` at runtime.
- Scan all 37 configured websites and 20 configured X accounts.
- JSON writes must be atomic and UTF-8.
- One source or article failure must not abort the scan.
- Do not copy X login credentials.

## Review Focus

- Invalid hour windows must fail before network activity.
- Duplicate update URLs must produce one item while retaining source identity.
- Article extraction failure must preserve URL, metadata, status, and error.
- X startup failure must mark all X sources unconfirmed without losing website results.
- MCP results must stay compact even when the JSON document contains long bodies.

---

### Task 1: Stable JSON export contract

**Files:**
- Create: `tests/test_exporter.py`
- Create: `src/competitor_scan_tool/exporter.py`

**Interfaces:**
- Produces: `build_document(...) -> dict`, `write_document(document, output_dir) -> Path`.

- [ ] Write failing tests for schema, deduplication, failed-content preservation, and atomic output.
- [ ] Run `pytest tests/test_exporter.py -q` and verify the feature is missing.
- [ ] Implement the smallest exporter that satisfies the contract.
- [ ] Run `pytest tests/test_exporter.py -q` and verify it passes.

### Task 2: Scan orchestration and failure isolation

**Files:**
- Create: `tests/test_scanner.py`
- Create: `src/competitor_scan_tool/scanner.py`
- Create/copy: `src/competitor_scan_tool/vendor/**`
- Create/copy: `config/websites.json`, `config/x_accounts.json`

**Interfaces:**
- Consumes: `build_document`, `write_document` from Task 1.
- Produces: `run_scan(hours, x_headless, ...) -> ScanArtifact`, `initialize_baseline(...)`.

- [ ] Write failing tests for hour validation, 37+20 configuration, X failure isolation, and content failure preservation.
- [ ] Run `pytest tests/test_scanner.py -q` and verify the feature is missing.
- [ ] Extract only the required collectors and implement dependency-injected orchestration.
- [ ] Run `pytest tests/test_scanner.py -q` and verify it passes.

### Task 3: MCP exposure and Pi configuration

**Files:**
- Create: `tests/test_mcp_server.py`
- Create: `src/competitor_scan_tool/mcp_server.py`
- Create: `mcp_server.py`
- Create: `.pi/mcp.json.example`
- Create: `pyproject.toml`, `requirements.txt`

**Interfaces:**
- Consumes: `run_scan` and `initialize_baseline` from Task 2.
- Produces: three FastMCP tools with compact return payloads.

- [ ] Write failing tests proving tool payloads omit full article bodies and expose the output path.
- [ ] Run `pytest tests/test_mcp_server.py -q` and verify the feature is missing.
- [ ] Implement MCP wrappers and configuration.
- [ ] Run `pytest tests/test_mcp_server.py -q` and verify it passes.

### Task 4: Documentation and end-to-end verification

**Files:**
- Create: `README.md`
- Create: `tests/test_package_contract.py`

**Interfaces:**
- Consumes: all previous tasks.
- Produces: install/run instructions and an offline end-to-end contract test.

- [ ] Write the package contract test for imports, config counts, and mocked end-to-end JSON creation.
- [ ] Run it and observe the expected failure.
- [ ] Add documentation and any missing packaging glue.
- [ ] Run the complete test suite and compile check.
- [ ] Copy the verified project to `/Users/bytedance/Desktop/develop/competitor-brief-pi-tool` without touching the source project, then rerun tests there.
