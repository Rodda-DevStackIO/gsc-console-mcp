"""Offline boundary tests for the paginated analytics helper."""

import asyncio

import pytest

from gsc_console_mcp import tools_analytics as analytics


class Pages:
    def __init__(self, *pages):
        self.pages = iter(pages)
        self.requests = []

    async def query_search_analytics(self, site_url, *, start_row, row_limit, **kwargs):
        self.requests.append((start_row, row_limit))
        page = next(self.pages)
        if callable(page):
            return await page()
        return {"rows": page}


@pytest.fixture(autouse=True)
def small_pages(monkeypatch):
    monkeypatch.setattr(analytics, "PAGE_SIZE", 2)


async def query(client, **kwargs):
    return await analytics.query_search_analytics_all(
        client, "sc-domain:example.org", start_date="2026-01-01", end_date="2026-01-02", **kwargs
    )


FIRST = [{"clicks": 1}, {"clicks": 2}]
PARTIAL = {"rows": FIRST, "pages_fetched": 1, "truncated": True}


@pytest.mark.parametrize("last, truncated", [([], False), ([{"clicks": 3}], True)])
async def test_remaining_limit_and_exhaustion(last, truncated):
    client = Pages(FIRST, last)
    result = await query(client, max_rows=3)
    assert client.requests == [(0, 2), (2, 1)]
    assert result == {"rows": FIRST + last, "pages_fetched": 2, "truncated": truncated}


async def test_overfull_page_respects_cap_in_progress_and_result():
    events = []
    client = Pages(FIRST, FIRST)
    result = await query(client, max_rows=3, report_progress=lambda *args: events.append(args))
    assert result == {"rows": FIRST + FIRST[:1], "pages_fetched": 2, "truncated": True}
    assert events == [(1, 2), (2, 3)]


@pytest.mark.parametrize("value", [0, -1, 1.5, True])
async def test_invalid_max_rows_never_requests_a_page(value):
    client = Pages([])
    with pytest.raises(ValueError, match="max_rows"):
        await query(client, max_rows=value)
    assert client.requests == []


@pytest.mark.parametrize("value", [-1, float("nan"), float("inf"), True])
async def test_invalid_timeout_never_requests_a_page(value):
    client = Pages([])
    with pytest.raises(ValueError, match="timeout_s"):
        await query(client, timeout_s=value)
    assert client.requests == []


@pytest.mark.parametrize("during_progress", [False, True])
async def test_timeout_interrupts_second_page_and_keeps_completed_page(during_progress):
    async def slow_page():
        await asyncio.sleep(0.2)
        return {"rows": []}

    async def progress(done, total):
        if during_progress and done == 2:
            await slow_page()

    client = Pages(FIRST, [] if during_progress else slow_page)
    assert await query(client, timeout_s=0.05, report_progress=progress) == PARTIAL
    assert client.requests == [(0, 2), (2, 2)]


async def test_async_progress_cancellation_rolls_back_second_page():
    async def progress(done, total):
        if done == 2:
            raise asyncio.CancelledError

    assert await query(Pages(FIRST, FIRST), report_progress=progress) == PARTIAL


async def test_cancellation_during_request_keeps_first_page():
    async def cancelled():
        raise asyncio.CancelledError

    assert await query(Pages(FIRST, cancelled)) == PARTIAL


async def test_client_timeout_error_is_not_a_pagination_deadline():
    async def failed_page():
        raise TimeoutError("client failure")

    with pytest.raises(TimeoutError, match="client failure"):
        await query(Pages(failed_page))
