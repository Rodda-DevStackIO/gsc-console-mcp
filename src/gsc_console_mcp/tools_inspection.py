"""URL inspection helpers — bounded concurrent batch over index:inspect.

``inspect_urls`` fans out single inspections under an
``asyncio.Semaphore`` (default 10 concurrent; hard cap 200 URLs per
call so one call stays inside a sane slice of the documented
2,000/day-per-property inspection quota). Per-URL failures are
captured in the result — one 500 never fails the batch (Review
Focus #5). Progress and cancellation mirror the analytics helper.
"""

from __future__ import annotations

import asyncio
import inspect
from typing import Any, Callable

from .client import GscClient, GscApiError

HARD_CAP = 200
DEFAULT_CONCURRENCY = 10


async def inspect_urls(
    client: GscClient,
    site_url: str,
    urls: list[str],
    *,
    max_urls: int = 50,
    concurrency: int = DEFAULT_CONCURRENCY,
    report_progress: Callable[[int, int], Any] | None = None,
) -> dict:
    """Inspect up to ``max_urls`` URLs concurrently.

    Returns ``{"results": [...], "count": int, "truncated": bool}`` where
    each result is ``{"url":…, "ok": True, "inspection": {...}}`` or
    ``{"url":…, "ok": False, "error": str}``. Raises ValueError above the
    200-URL hard cap. ``truncated`` is True when cancellation stopped the
    batch early (results completed so far are kept).
    """
    if len(urls) > HARD_CAP:
        raise ValueError(
            f"Refusing to inspect {len(urls)} URLs in one call — hard cap is {HARD_CAP}. "
            "Chunk the list and call inspect_urls per chunk (quota: 2,000 inspections/day/property)."
        )
    selected = urls[:max_urls]
    truncated = len(urls) > max_urls

    sem = asyncio.Semaphore(max(1, concurrency))
    completed: list[dict] = []
    total = len(selected)

    async def one(url: str) -> None:
        async with sem:
            try:
                inspection = await client.inspect_url(site_url, url)
                entry: dict[str, Any] = {"url": url, "ok": True, "inspection": inspection}
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # per-URL isolation (Review Focus #5)
                entry = {"url": url, "ok": False, "error": str(exc)}
            completed.append(entry)
            if report_progress is not None:
                result_cb = report_progress(len(completed), total)
                if inspect.isawaitable(result_cb):
                    await result_cb

    try:
        await asyncio.gather(*(one(u) for u in selected))
    except asyncio.CancelledError:
        # MCP cancellation: keep the URLs that finished, stop the rest.
        truncated = True
    return {"results": completed, "count": len(completed), "truncated": truncated}
