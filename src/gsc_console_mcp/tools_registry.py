"""Analytics, inspection, and local utility tool registrations.

query_search_analytics / query_search_analytics_all map to
searchanalytics.query (the latter auto-paginates); inspect_url /
inspect_urls map to urlInspection.index.inspect (the latter a bounded
batch). get_capabilities / doctor are local-only (no network).
"""

from __future__ import annotations

import os
import re
from datetime import date
from typing import Any

from typing_extensions import TypedDict

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import __version__, auth
from .mcp_errors import guarded
from .tools_analytics import Filter, query_search_analytics_all
from .tools_inspection import inspect_urls
from .tools_sites import _check_site_url
from .validation import is_http_url

_READ = ToolAnnotations(read_only_hint=True, open_world_hint=True)
_LOCAL = ToolAnnotations(read_only_hint=True, open_world_hint=False)

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class AnalyticsResult(TypedDict):
    endpoint: str
    data: dict[str, Any]


class AnalyticsAllResult(TypedDict):
    endpoint: str
    rows: list[dict[str, Any]]
    truncated: bool
    pages_fetched: int


class InspectResult(TypedDict):
    endpoint: str
    data: dict[str, Any]


class InspectBatchResult(TypedDict):
    endpoint: str
    results: list[dict[str, Any]]
    count: int
    truncated: bool


class LocalResult(TypedDict):
    auth_mode: str
    credentials_path_set: bool
    allow_write: bool
    allow_destructive: bool
    version: str
    tool_count: int


class CapabilitiesResult(TypedDict):
    tools: list[str]
    auth: dict[str, Any]
    endpoints: list[str]


def _check_dates(start_date: str, end_date: str) -> None:
    for name, value in (("start_date", start_date), ("end_date", end_date)):
        if not _DATE_RE.fullmatch(value):
            raise ToolError(f"Invalid {name} {value!r}: expected YYYY-MM-DD (e.g. 2026-12-01).")
        try:
            date.fromisoformat(value)
        except ValueError as exc:
            raise ToolError(f"Invalid {name} {value!r}: expected a real calendar date.") from exc
    if start_date > end_date:
        raise ToolError(f"start_date {start_date} is after end_date {end_date}.")


def _check_http_url(url: str, field: str) -> None:
    if not is_http_url(url):
        raise ToolError(f"Invalid {field} {url!r}: expected a fully-qualified URL (https://…).")


def _progress_reporter(ctx: Context | None):
    """Wire helper progress callbacks to MCP notifications/progress.

    The SDK's ``report_progress`` is a documented no-op when the caller
    supplied no progress token, so no manual token lookup is needed (an
    earlier attribute-based lookup on the meta TypedDict could never
    match and silently disabled all progress — reviewer finding #2).
    The reporter is async and awaited inline by the helpers, so each
    notification is delivered before the tool proceeds. Reporting is
    best-effort: a failed notification never fails the tool call.
    """
    if ctx is None:
        return None

    async def report(done: int, total: int) -> None:
        try:
            await ctx.report_progress(float(done), float(total))
        except Exception:
            pass

    return report


def register(mcp: MCPServer, get_client) -> None:
    """Register analytics, inspection and local tools."""

    @mcp.tool(
        name="query_search_analytics",
        title="Query search performance data",
        description=(
            "POST searchAnalytics.query — clicks/impressions/CTR/position grouped by any dimensions "
            "(query, page, country, device, date, hour, searchAppearance), all search types "
            "(web/image/video/news/discover/googleNews), filters (contains/equals/notContains/notEquals/"
            "includingRegex/excludingRegex), dataState all|final|hourly_all, one page up to 25,000 rows. "
            "Use query_search_analytics_all for full exports. Read-only."
        ),
        annotations=_READ,
    )
    @guarded
    async def query_search_analytics(
        site_url: str,
        start_date: str,
        end_date: str,
        dimensions: list[str] | None = None,
        search_type: str = "web",
        filters: list[Filter] | None = None,
        aggregation_type: str | None = None,
        data_state: str | None = None,
        row_limit: int = 25000,
        start_row: int = 0,
    ) -> AnalyticsResult:
        _check_site_url(site_url)
        _check_dates(start_date, end_date)
        client = get_client(False)
        data = await client.query_search_analytics(
            site_url,
            start_date=start_date,
            end_date=end_date,
            dimensions=dimensions,
            search_type=search_type,
            dimension_filter_groups=filters,
            aggregation_type=aggregation_type,
            data_state=data_state,
            row_limit=row_limit,
            start_row=start_row,
        )
        return {"endpoint": "searchanalytics.query", "data": data}

    @mcp.tool(
        name="query_search_analytics_all",
        title="Full paginated analytics export",
        description=(
            "Auto-paginates searchAnalytics.query (25,000-row pages) until data is exhausted or a cap "
            "stops it. Returns rows, a truncated flag and pages_fetched — truncated means the export "
            "stopped early (max_rows/timeout/cancellation), not that the data ended. Read-only."
        ),
        annotations=_READ,
    )
    @guarded
    async def query_search_analytics_all_tool(
        site_url: str,
        start_date: str,
        end_date: str,
        dimensions: list[str] | None = None,
        search_type: str = "web",
        filters: list[Filter] | None = None,
        max_rows: int = 100000,
        timeout_s: float = 120.0,
        ctx: Context | None = None,
    ) -> AnalyticsAllResult:
        _check_site_url(site_url)
        _check_dates(start_date, end_date)
        client = get_client(False)
        result = await query_search_analytics_all(
            client,
            site_url,
            start_date=start_date,
            end_date=end_date,
            dimensions=dimensions,
            search_type=search_type,
            dimension_filter_groups=filters,
            max_rows=max_rows,
            timeout_s=timeout_s,
            report_progress=_progress_reporter(ctx),
        )
        return {
            "endpoint": "searchanalytics.query",
            "rows": result["rows"],
            "truncated": result["truncated"],
            "pages_fetched": result["pages_fetched"],
        }

    @mcp.tool(
        name="inspect_url",
        title="Inspect one URL's index status",
        description=(
            "POST urlInspection/index:inspect — index verdict, coverage state, last crawl, page fetch "
            "state, robots state, Google vs user canonical, rich results for one URL under the "
            "property. Counts against the 2,000/day-per-property inspection quota. Read-only."
        ),
        annotations=_READ,
    )
    @guarded
    async def inspect_url(site_url: str, inspection_url: str, language_code: str = "en-US") -> InspectResult:
        _check_site_url(site_url)
        _check_http_url(inspection_url, "inspection_url")
        client = get_client(False)
        data = await client.inspect_url(site_url, inspection_url, language_code=language_code)
        return {"endpoint": "urlInspection.index.inspect", "data": data}

    @mcp.tool(
        name="inspect_urls",
        title="Batch-inspect up to 200 URLs",
        description=(
            "Concurrent batch over urlInspection/index:inspect (default 50 URLs, hard cap 200 per "
            "call, 10 concurrent). Per-URL failures are reported inside results and never fail the "
            "batch. Counts against the 2,000/day-per-property quota — chunk large lists. Read-only."
        ),
        annotations=_READ,
    )
    @guarded
    async def inspect_urls_tool(
        site_url: str,
        urls: list[str],
        max_urls: int = 50,
        concurrency: int = 10,
        ctx: Context | None = None,
    ) -> InspectBatchResult:
        _check_site_url(site_url)
        client = get_client(False)
        result = await inspect_urls(
            client,
            site_url,
            urls,
            max_urls=max_urls,
            concurrency=concurrency,
            report_progress=_progress_reporter(ctx),
        )
        return {
            "endpoint": "urlInspection.index.inspect",
            "results": result["results"],
            "count": result["count"],
            "truncated": result["truncated"],
        }

    @mcp.tool(
        name="get_capabilities",
        title="Server capabilities and tool list",
        description="Local-only (no network): tool names, the 10 Google API endpoints covered, auth mode and write-gate states.",
        annotations=_LOCAL,
    )
    async def get_capabilities() -> CapabilitiesResult:
        from .server import ENDPOINTS, TOOL_NAMES

        return {
            "tools": sorted(TOOL_NAMES),
            "auth": {
                "mode": "service_account",
                "credentials_path_set": bool(os.environ.get(auth.CREDENTIALS_ENV)),
                "allow_write": auth.env_flag(auth.WRITE_FLAG_ENV),
                "allow_destructive": auth.env_flag(auth.DESTRUCTIVE_FLAG_ENV),
            },
            "endpoints": list(ENDPOINTS),
        }

    @mcp.tool(
        name="doctor",
        title="Check local setup (no network)",
        description="Local-only: auth mode, whether GSC_CREDENTIALS_PATH is set, write-gate states, version, tool count. Makes no API calls.",
        annotations=_LOCAL,
    )
    async def doctor() -> LocalResult:
        from .server import TOOL_NAMES

        return {
            "auth_mode": "service_account",
            "credentials_path_set": bool(os.environ.get(auth.CREDENTIALS_ENV)),
            "allow_write": auth.env_flag(auth.WRITE_FLAG_ENV),
            "allow_destructive": auth.env_flag(auth.DESTRUCTIVE_FLAG_ENV),
            "version": __version__,
            "tool_count": len(TOOL_NAMES),
        }
