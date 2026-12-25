"""Search analytics helpers — auto-pagination over searchAnalytics.query.

``query_search_analytics_all`` walks the API's 25,000-row pages until
the data is exhausted, a cap (``max_rows``) or a timeout stops it, or
the caller cancels (the MCP tool layer wires cancellation and progress
notifications to this function). The result always carries a
``truncated`` flag so a stopped loop is never mistaken for complete
data (Review Focus #3).
"""

from __future__ import annotations

import asyncio
import inspect
import time
from typing import Any, Callable, Literal, TypedDict

from .client import GscClient

PAGE_SIZE = 25000

FilterOperator = Literal[
    "contains", "equals", "notContains", "notEquals", "includingRegex", "excludingRegex"
]


class Filter(TypedDict):
    """One dimension filter — the searchAnalytics filter shape."""

    dimension: str  # query | page | country | device | searchAppearance
    operator: FilterOperator
    expression: str


async def query_search_analytics_all(
    client: GscClient,
    site_url: str,
    *,
    start_date: str,
    end_date: str,
    dimensions: list[str] | None = None,
    search_type: str = "web",
    dimension_filter_groups: list | None = None,
    max_rows: int = 100000,
    timeout_s: float = 120.0,
    report_progress: Callable[[int, int], Any] | None = None,
) -> dict:
    """Paginate searchAnalytics.query until exhausted or a cap stops it.

    Returns ``{"rows": [...], "truncated": bool, "pages_fetched": int}``.
    Stops on: a short page (complete — truncated=False), ``max_rows``
    reached (truncated=True), ``timeout_s`` elapsed (truncated=True,
    partial rows kept), or cancellation via ``report_progress`` raising
    ``asyncio.CancelledError`` (truncated=True, rows so far kept).
    """
    rows: list[dict] = []
    start_row = 0
    pages = 0
    deadline = time.monotonic() + timeout_s
    truncated = False

    while True:
        remaining = max_rows - len(rows)
        page_limit = min(PAGE_SIZE, remaining)
        result = await client.query_search_analytics(
            site_url,
            start_date=start_date,
            end_date=end_date,
            dimensions=dimensions,
            search_type=search_type,
            dimension_filter_groups=dimension_filter_groups,
            row_limit=page_limit,
            start_row=start_row,
        )
        page_rows = result.get("rows", [])
        rows.extend(page_rows)
        pages += 1
        start_row += len(page_rows)
        if report_progress is not None:
            try:
                result_cb = report_progress(pages, len(rows))
                if inspect.isawaitable(result_cb):
                    await result_cb
            except asyncio.CancelledError:
                # MCP cancellation: roll back the in-flight page and stop
                # with the rows completed so far (truncated=True).
                before = len(rows) - len(page_rows)
                rows = rows[:before]
                pages -= 1
                truncated = True
                break
        if len(page_rows) < page_limit:
            break  # exhausted — not truncated
        if len(rows) >= max_rows:
            truncated = True
            break
        if time.monotonic() >= deadline:
            truncated = True
            break

    if len(rows) > max_rows:
        rows = rows[:max_rows]
        truncated = True
    return {"rows": rows, "truncated": truncated, "pages_fetched": pages}
