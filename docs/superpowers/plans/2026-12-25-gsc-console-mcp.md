# gsc-console-mcp Implementation Plan (Python v1, superseded)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Status:** superseded by Rust migration — see
`docs/superpowers/plans/2026-12-25-rust-migration.md`.
The project was migrated to Rust in December 2026 (branch
`rust-migration`, commit `2aa1bb0`). The Python reference is preserved
on the `python-reference` branch at commit `c1670d3`. This plan remains
as historical context; the authoritative plan is the Rust migration plan.

**Goal:** Build our own stdio MCP server in `./gsc-console-mcp` exposing Google Search Console's 10 API methods faithfully (full parameters), plus two clearly-labelled helpers (paginated analytics, batch inspection), authenticating with the owner's existing service-account key.

**Architecture:** A thin `httpx` REST client (`client.py`) implements the 10 endpoint methods; FastMCP tool functions (official `mcp` SDK, `from mcp.server.fastmcp import FastMCP`) are 1:1 adapters over it. `auth.py` mints scoped tokens (readonly vs full) and owns the write gates. No service layer, no DB, no HTTP mode — helpers are loops over core calls.

**Tech Stack:** Python ≥3.11, `mcp` (official Python SDK, FastMCP), `google-auth`, `httpx`, `pytest` (+ `pytest-asyncio` only if needed for batch tests), `uv` for env/tooling.

**Spec:** `gsc-console-mcp/docs/superpowers/specs/2026-12-25-gsc-console-mcp-design.md`

## Global Constraints

- **MCP spec 2026-07-28 compliance** (spec §"MCP server design"): every
  tool carries ToolAnnotations (readOnlyHint/destructiveHint/
  idempotentHint/openWorldHint); every tool declares an `outputSchema`
  and returns `structuredContent` plus a serialized-JSON TextContent
  block; Google API / gate / validation failures are returned as
  tool-execution errors (`isError:true` with actionable messages),
  never as protocol errors; nothing is ever printed to stdout —
  diagnostics via the `logging` capability or stderr; long-running
  tools (`query_search_analytics_all`, `inspect_urls`) accept the MCP
  context, emit `notifications/progress` when a progress token exists,
  and stop on `notifications/cancelled`.
- Stdio transport only; local `uv`/`uvx`-from-path distribution; no PyPI in v1.
- Service-account auth only in v1 via `GSC_CREDENTIALS_PATH`; no OAuth command, no token files.
- Scopes: reads use `https://www.googleapis.com/auth/webmasters.readonly`; writes use `https://www.googleapis.com/auth/webmasters`.
- Writes (`add_site`, `delete_site`, `submit_sitemap`, `delete_sitemap`) require `GSC_ALLOW_WRITE=true` (accept `1`/`true`, case-insensitive); deletes additionally require `GSC_ALLOW_DESTRUCTIVE=true` **including for `dry_run`**.
- Every write tool supports `dry_run: bool = False` returning the exact request (method, URL, body) with zero network calls.
- `inspect_urls`: `max_urls` default 50, hard cap 200/call, concurrency default 10.
- `query_search_analytics_all`: page size 25,000, `max_rows` default 100,000, overall timeout parameter, `truncated: bool` in result.
- Google error bodies surface verbatim in tool errors; never return empty-success on failure.
- No CWV/Links/Crawl Stats/Page-Indexing aggregates, no Indexing API, no history DB, no HTTP mode (spec non-goals).

## Review Focus

1. `siteUrl` values like `sc-domain:devstackio.com` must be URL-path-encoded (`sc-domain%3A…`) — test asserts the encoded path.
2. A 401 mid-batch (token expiry) must refresh once and retry that call, not fail the batch — test with a transport that 401s once.
3. `query_search_analytics_all` must stop when a page returns fewer rows than requested or `max_rows` is hit (`truncated=True` only in the cap case) — never loop forever on a repeating full page.
4. Write-gate bypass attempts: `dry_run=True` on a delete without `GSC_ALLOW_DESTRUCTIVE` must still refuse; write call without `GSC_ALLOW_WRITE` must refuse before any HTTP — tests assert the mock transport received zero calls.
5. Batch inspection of 200 URLs must respect the concurrency cap and isolate per-URL errors (one 500 does not fail the batch) — test asserts max in-flight ≤ cap and partial results present.
6. Google 400/403 responses must come back as `isError:true` tool results whose text names the bad input and the expected form (e.g. siteUrl format, missing `GSC_ALLOW_WRITE`) — not as raised exceptions escaping the tool, and not as empty successes.
7. Tool surface must carry spec metadata: annotations per tool (read-only vs destructive flags) and `outputSchema` on every tool — test asserts the registered tool objects' annotation values.

---

### Task 1: Scaffold, config/gates, and auth module

**Files:**
- Create: `gsc-console-mcp/pyproject.toml`
- Create: `gsc-console-mcp/src/gsc_console_mcp/__init__.py`
- Create: `gsc-console-mcp/src/gsc_console_mcp/auth.py`
- Test: `gsc-console-mcp/tests/test_auth.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `auth.env_flag(name: str) -> bool` — true iff env value in {"1","true"} case-insensitive.
  - `auth.require_write(destructive: bool = False) -> None` — raises `auth.WriteGateError` unless `GSC_ALLOW_WRITE` (and `GSC_ALLOW_DESTRUCTIVE` when destructive) set.
  - `auth.load_credentials(path: str | None, *, write: bool) -> google.oauth2.service_account.Credentials` — `Credentials.from_service_account_file(path or $GSC_CREDENTIALS_PATH, scopes=[readonly|full])`; raises `auth.AuthConfigError` with a fix-it message when path missing/unset.
  - `auth.bearer_header(creds) -> dict[str, str]` — refreshes via `google.auth.transport.requests.Request()` when expired, returns `{"Authorization": f"Bearer {creds.token}"}`.
  - `pyproject.toml`: project `gsc-console-mcp`, script `gsc-console-mcp = gsc_console_mcp.server:main`, deps pinned `mcp`, `google-auth`, `httpx`; dev dep `pytest`.

- [ ] **Step 1: Write failing tests** — `env_flag` truthy/falsy spellings; `require_write` refuses with both flags unset (mock transport not involved; assert exception type/message mentions the missing var); destructive requires the second flag even when write flag set; `load_credentials` with a synthetic service-account JSON fixture (generated throwaway RSA key in-test, fake email) returns creds whose `requires_scopes`/scopes match readonly vs write.

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest tests/test_auth.py -v` (from `gsc-console-mcp/`)
Expected: FAIL — module not found / functions undefined.

- [ ] **Step 3: Implement `auth.py`** per Interfaces (google-auth: `service_account.Credentials.from_service_account_file(path, scopes=[...])`; refresh via `google.auth.transport.requests.Request`). Create `pyproject.toml` + `__init__.py`, `git init` in `gsc-console-mcp/`.

- [ ] **Step 4: Run tests** — Expected: PASS.

- [ ] **Step 5: Commit** — `feat: scaffold gsc-console-mcp with auth + write gates`

### Task 2: REST client — sites & sitemaps endpoints

**Files:**
- Create: `gsc-console-mcp/src/gsc_console_mcp/client.py`
- Test: `gsc-console-mcp/tests/test_client_sites_sitemaps.py`

**Interfaces:**
- Consumes: Task 1 `auth`.
- Produces: `class GscClient:` with `__init__(self, credentials, *, transport: httpx.AsyncHTTPTransport | None = None, timeout: float = 60.0)` and async methods:
  - `list_sites() -> dict` — GET `/webmasters/v3/sites`
  - `get_site(site_url: str) -> dict` — GET `/webmasters/v3/sites/{siteUrl}`
  - `add_site(site_url: str, *, dry_run: bool = False) -> dict` — PUT sites; gated in tool layer (Task 5), client only builds/sends.
  - `delete_site(site_url: str, *, dry_run: bool = False) -> dict`
  - `list_sitemaps(site_url: str, sitemap_index: str | None = None) -> dict`
  - `get_sitemap(site_url: str, feedpath: str) -> dict`
  - `submit_sitemap(site_url: str, feedpath: str, *, dry_run: bool = False) -> dict`
  - `delete_sitemap(site_url: str, feedpath: str, *, dry_run: bool = False) -> dict`
  - Module helpers: `build_request(method, url, *, params=None, json=None) -> dict` (pure; used for dry-run output), `encode_site_url(site_url: str) -> str` (quote with `safe=""`).
  - Errors: `client.GscApiError(status: int, body: str)` raised on non-2xx after retries; retries (max 3, backoff 0.5s×2^n) only on 429/5xx; single 401 → refresh token once → retry.

Base URLs: `https://www.googleapis.com` (webmasters v3) and `https://searchconsole.googleapis.com` (v1 inspection, Task 4).

- [ ] **Step 1: Write failing tests** — with `httpx.MockTransport` handler recording requests: `list_sites` hits GET `/webmasters/v3/sites`; `get_site("sc-domain:devstackio.com")` path contains `sc-domain%3Adevstackio.com`; `submit_sitemap(dry_run=True)` returns the PUT request dict and records **zero** HTTP calls; a 500-then-200 handler succeeds after retry; a persistent 403 raises `GscApiError` with body preserved; 401-once handler recovers (Review Focus #2).

- [ ] **Step 2: Run tests to verify failure** — Expected: FAIL (client undefined).

- [ ] **Step 3: Implement** client methods above (async httpx; `auth.bearer_header` per request or cached until expiry — builder's choice, but refresh-on-401 must exist).

- [ ] **Step 4: Run tests** — Expected: PASS.

- [ ] **Step 5: Commit** — `feat: REST client for sites/sitemaps endpoints`

### Task 3: Search analytics query + paginated helper

**Files:**
- Create: `gsc-console-mcp/src/gsc_console_mcp/tools_analytics.py`
- Modify: `gsc-console-mcp/src/gsc_console_mcp/client.py` (add `query_search_analytics`)
- Test: `gsc-console-mcp/tests/test_analytics.py`

**Interfaces:**
- Consumes: Task 2 `GscClient`.
- Produces:
  - `GscClient.query_search_analytics(site_url, *, start_date, end_date, dimensions=None, search_type="web", dimension_filter_groups=None, aggregation_type=None, data_state=None, row_limit=25000, start_row=0) -> dict` — POST `/webmasters/v3/sites/{siteUrl}/searchAnalytics/query`; body includes only non-None optional fields; `row_limit` clamped to 1..25000.
  - `tools_analytics.query_search_analytics_all(client, site_url, *, start_date, end_date, dimensions=None, search_type="web", dimension_filter_groups=None, max_rows=100000, timeout_s=120.0, report_progress=None) -> dict` returning `{"rows": [...], "truncated": bool, "pages_fetched": int}`; loops `start_row += len(page)`; stops on short page (not truncated), on `max_rows` (truncated=True), or on timeout (truncated=True). Raises `TimeoutError` subclass or returns partial+truncated — pick partial+truncated (document in docstring). `report_progress(pages_done: int, rows_so_far: int) -> None` is called after each page; the tool layer wires it to `ctx.report_progress` when a progress token exists (spec §cancellation/progress). Cancellation: the tool wraps the call in `asyncio` task cancellation handling — an MCP `notifications/cancelled` aborts the loop (test: report_progress raising a `CancelledError` on page 2 ends the helper with rows from page 1 and `truncated=True`).
  - Structured filter type: `Filter` TypedDict `{dimension: str, operator: Literal["contains","equals","notContains","notEquals","includingRegex","excludingRegex"], expression: str}`; tool layer wraps into `dimensionFilterGroups` (one group, AND within group) unless raw groups supplied raw.

- [ ] **Step 1: Write failing tests** — request body fidelity (hourly dimension + `dataState="hourly_all"` + regex filter pass through verbatim); rowLimit clamp 99999→25000; helper merges 3 mock pages (25000/25000/7) into 50007 rows `truncated=False`; helper with `max_rows=30000` returns 30000 rows `truncated=True` and makes exactly 2 requests; helper stops on empty first page without error; timeout path returns partial with `truncated=True` (inject tiny timeout); cancellation path (report_progress raising `asyncio.CancelledError` on page 2 → result has page-1 rows, `truncated=True`).

- [ ] **Step 2: Run tests to verify failure** — Expected: FAIL.

- [ ] **Step 3: Implement** client method + helper (async loop with `asyncio.wait_for`/deadline check between pages; deadline check is the specified algorithm — do not add per-request reimplementation).

- [ ] **Step 4: Run tests** — Expected: PASS.

- [ ] **Step 5: Commit** — `feat: search analytics query + paginated helper`

### Task 4: URL inspection single + batch

**Files:**
- Create: `gsc-console-mcp/src/gsc_console_mcp/tools_inspection.py`
- Modify: `gsc-console-mcp/src/gsc_console_mcp/client.py` (add `inspect_url`)
- Test: `gsc-console-mcp/tests/test_inspection.py`

**Interfaces:**
- Consumes: Task 2 `GscClient`.
- Produces:
  - `GscClient.inspect_url(site_url: str, inspection_url: str, language_code: str = "en-US") -> dict` — POST `https://searchconsole.googleapis.com/v1/urlInspection/index:inspect` body `{"inspectionUrl":…, "siteUrl":…, "languageCode":…}`; returns `inspectionResult` object.
  - `tools_inspection.inspect_urls(client, site_url, urls: list[str], *, max_urls=50, concurrency=10, report_progress=None) -> dict` returning `{"results": [{"url":…, "ok": true, "inspection": {...}} | {"url":…, "ok": false, "error": str}], "count": int}`; raises `ValueError` if `len(urls) > 200` (hard cap) — message says to chunk; uses `asyncio.Semaphore(concurrency)`; per-URL exceptions captured, never raised. `report_progress(done: int, total: int)` fires after each URL completes; tool layer wires it to `ctx.report_progress` when a progress token exists; MCP cancellation cancels the gather and returns the results completed so far with `truncated=True` (add `truncated` key to the result when cancellation or the 200-cap stop it).

- [ ] **Step 1: Write failing tests** — single inspect body/URL fidelity; batch of 12 with concurrency=3 asserts mock max in-flight ≤3; one URL 500s → its entry `ok=False`, others `ok=True`; 201 URLs → `ValueError`; empty list → `{"results": [], "count": 0}`.

- [ ] **Step 2: Run tests to verify failure** — Expected: FAIL.

- [ ] **Step 3: Implement** per Interfaces (asyncio.gather + semaphore; no threads).

- [ ] **Step 4: Run tests** — Expected: PASS.

- [ ] **Step 5: Commit** — `feat: URL inspection + bounded batch helper`

### Task 5: FastMCP server wiring (14 tools, gates, doctor/capabilities)

**Files:**
- Create: `gsc-console-mcp/src/gsc_console_mcp/server.py`
- Create: `gsc-console-mcp/src/gsc_console_mcp/tools_sites.py`
- Create: `gsc-console-mcp/src/gsc_console_mcp/tools_sitemaps.py`
- Test: `gsc-console-mcp/tests/test_server.py`

**Interfaces:**
- Consumes: Tasks 1–4.
- Produces:
  - `server.create_server(client_factory=None) -> FastMCP` registering exactly: `list_sites`, `get_site`, `add_site`, `delete_site`, `list_sitemaps`, `get_sitemap`, `submit_sitemap`, `delete_sitemap`, `query_search_analytics`, `query_search_analytics_all`, `inspect_url`, `inspect_urls`, `get_capabilities`, `doctor`.
  - `server.main() -> None` — builds client from env (`GSC_CREDENTIALS_PATH`), `mcp.run()` stdio.
  - Tool-layer gate rule: write tools call `auth.require_write(destructive=…)` **before** any client call (dry-run included for deletes); write tools use write-scoped credentials, reads readonly-scoped. Client factory is injectable for tests.
  - `doctor` returns local-only dict `{"auth_mode": "service_account", "credentials_path_set": bool, "allow_write": bool, "allow_destructive": bool, "version": …, "tool_count": 14}` — no network.
  - `get_capabilities` returns `{"tools": [names…], "auth": {"mode":…, "allow_write":…, "allow_destructive":…}, "endpoints": [10 method strings]}` — no network.

- [ ] **Step 1: Write failing tests** — in-process MCP client (official SDK `ClientSession` over FastMCP, or direct tool-func calls if transport plumbing fights back — builder picks, test intent fixed): tool list equals the 14 names; registered tool objects carry the spec annotations (e.g. `list_sites.readOnlyHint=True`; `delete_sitemap.destructiveHint=True`; `doctor.openWorldHint=False`) and a non-empty `outputSchema` (Review Focus #7); `doctor` shape + no-HTTP assertion (mock transport zero calls); write tool without env flags returns an `isError:true` result naming `GSC_ALLOW_WRITE` with zero HTTP calls (Review Focus #6); delete `dry_run` without destructive flag refuses; `submit_sitemap(dry_run=True)` with flags set returns request dict and zero HTTP calls (against fake client factory).

- [ ] **Step 2: Run tests to verify failure** — Expected: FAIL.

- [ ] **Step 3: Implement** server + tool modules splitting registration by area (sites/sitemaps/analytics/inspection files above); every tool registered with ToolAnnotations + outputSchema per the spec §"MCP server design"; Google/gate/validation failures caught at the tool boundary and returned as `isError:true` results with actionable text (spec: tool execution errors, not protocol errors); diagnostics via `ctx.info`/stderr only — assert no stdout writes in one test (capture fd 1 during a `doctor` call).

- [ ] **Step 4: Run full suite** — `uv run pytest -q` Expected: PASS all tasks' tests.

- [ ] **Step 5: Commit** — `feat: FastMCP server with 14 endpoint-faithful tools`

### Task 6: README + live read-only smoke (manual gate)

**Files:**
- Create: `gsc-console-mcp/README.md`

**Interfaces:** Consumes all prior tasks. Produces operator docs; no code.

- [ ] **Step 1: Write README** — what it is/isn't (API ceiling spelled out), service-account setup (reuse existing key path pattern, `GSC_CREDENTIALS_PATH`, `GSC_ALLOW_WRITE` semantics), OpenCode `opencode.jsonc` snippet registering it as `gsc2` alongside the incumbent (replace-vs-alongside left as a commented choice), full 14-tool table, quota notes, `uv run pytest` + `uvx --from . gsc-console-mcp` launch lines for Windows paths.

- [ ] **Step 2: Live read-only smoke** (manual, owner key, no writes): `doctor` → `list_sites` (expect `sc-domain:devstackio.com`) → `inspect_url` homepage → `query_search_analytics` 7-day by `date` limit 5. Record outputs in the PR/task notes, not in the repo. Any failure = fix in the owning task, not a README workaround.

- [ ] **Step 3: Full suite once more** — Expected: PASS, zero network in tests (grep tests for real URLs is fine; no live calls).

- [ ] **Step 4: Commit** — `docs: README + live read-only smoke notes`
