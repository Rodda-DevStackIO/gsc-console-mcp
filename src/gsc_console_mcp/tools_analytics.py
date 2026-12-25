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
import math
from typing import Any, Callable, Literal

from typing_extensions import TypedDict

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
    completed pages kept), or cancellation during a request or progress
    callback (truncated=True, completed pages kept). A zero timeout allows
    one page. Requires a positive integer cap and finite nonnegative timeout.
    """
    if type(max_rows) is not int or max_rows <= 0:
        raise ValueError("max_rows must be a positive integer")
    if type(timeout_s) not in (int, float) or not math.isfinite(timeout_s) or timeout_s < 0:
        raise ValueError("timeout_s must be finite and nonnegative")

    rows: list[dict] = []
    pages = 0
    truncated = True
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    budget = asyncio.timeout_at(deadline if timeout_s else None)
    try:
        async with budget:
            while len(rows) < max_rows:
                page_limit = min(PAGE_SIZE, max_rows - len(rows))
                result = await client.query_search_analytics(
                    site_url,
                    start_date=start_date,
                    end_date=end_date,
                    dimensions=dimensions,
                    search_type=search_type,
                    dimension_filter_groups=dimension_filter_groups,
                    row_limit=page_limit,
                    start_row=len(rows),
                )
                page_rows = result.get("rows", [])[:page_limit]
                if report_progress is not None:
                    result_cb = report_progress(pages + 1, len(rows) + len(page_rows))
                    if inspect.isawaitable(result_cb):
                        await result_cb
                # Commit only after progress succeeds, so cancellation needs no rollback.
                rows.extend(page_rows)
                pages += 1
                if len(page_rows) < page_limit:
                    truncated = False
                    break
                if loop.time() >= deadline:
                    break
    except asyncio.CancelledError:
        pass  # Return the completed pages.
    except TimeoutError:
        if not budget.expired():
            raise  # An independent client or callback failure.
    return {"rows": rows, "truncated": truncated, "pages_fetched": pages}
