"""URL inspection helpers — bounded concurrent batch over index:inspect.

``inspect_urls`` fans out single inspections under an
``asyncio.Semaphore`` (at most 10 concurrent; hard cap 200 URLs per
call so one call stays inside a sane slice of the documented
2,000/day-per-property inspection quota). Per-URL failures are
captured in the result — one 500 never fails the batch (Review
Focus #5). Progress and cancellation mirror the analytics helper.
"""

from __future__ import annotations

import asyncio
import inspect
from typing import Any, Callable

from .client import GscClient
from .validation import is_http_url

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
    200-URL hard cap. Nonpositive limits select no URLs. ``truncated`` is
    True when the limit or cancellation stops the batch early.
    """
    if len(urls) > HARD_CAP:
        raise ValueError(
            f"Refusing to inspect {len(urls)} URLs in one call — hard cap is {HARD_CAP}. "
            "Chunk the list and call inspect_urls per chunk (quota: 2,000 inspections/day/property)."
        )
    selected = urls[:max(0, max_urls)]
    truncated = len(selected) < len(urls)

    sem = asyncio.Semaphore(min(DEFAULT_CONCURRENCY, max(1, concurrency)))
    completed: list[dict] = []
    total = len(selected)

    async def inspect_one(url: str) -> dict:
        try:
            if not is_http_url(url):
                raise ValueError("Expected an absolute HTTP or HTTPS URL")
            inspection = await client.inspect_url(site_url, url)
            return {"url": url, "ok": True, "inspection": inspection}
        except Exception as exc:
            return {"url": url, "ok": False, "error": str(exc)}

    stopped = False

    async def one(url: str) -> None:
        nonlocal stopped
        async with sem:
            if stopped:
                return
            try:
                entry = await inspect_one(url)
                if stopped:
                    return
                completed.append(entry)
                if report_progress is not None:
                    result_cb = report_progress(len(completed), total)
                    if inspect.isawaitable(result_cb):
                        await result_cb
            except asyncio.CancelledError:
                # Stop queued siblings before releasing this semaphore slot.
                stopped = True
                raise

    tasks = [asyncio.create_task(one(u)) for u in selected]
    try:
        await asyncio.gather(*tasks)
    except asyncio.CancelledError:
        for task in tasks:
            if not task.cancelling():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        truncated = True
    return {"results": completed, "count": len(completed), "truncated": truncated}
