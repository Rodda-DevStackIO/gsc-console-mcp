"""Offline checks for inspection quota and cancellation boundaries."""

import asyncio

import pytest

from gsc_console_mcp.tools_inspection import inspect_urls

SITE = "sc-domain:example.com"
URLS = [f"https://example.com/{i}" for i in range(200)]


class RecordingClient:
    def __init__(self):
        self.started = []
        self.active = self.peak = 0

    async def inspect_url(self, site, url):
        self.started.append(url)
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            await asyncio.sleep(0)
            return {}
        finally:
            self.active -= 1


@pytest.mark.parametrize("requested, expected", [(3, 3), (200, 10)])
async def test_full_batch_limits_in_flight_inspections(requested, expected):
    client = RecordingClient()
    result = await inspect_urls(client, SITE, URLS, max_urls=200, concurrency=requested)
    assert client.peak == expected
    assert result["count"] == 200
    assert not result["truncated"]


async def test_negative_limit_cannot_dispatch_inspections():
    client = RecordingClient()
    result = await inspect_urls(client, SITE, URLS, max_urls=-1)
    assert client.started == []
    assert result == {"results": [], "count": 0, "truncated": True}


async def test_malformed_urls_are_local_errors_with_progress():
    client = RecordingClient()
    bad = [
        "", "relative", "ftp://example.com", "https:///path", "https://[",
        "https://bad host/", "https://example.com:99999/",
    ]
    events = []
    result = await inspect_urls(
        client, SITE, [*bad, URLS[0]], report_progress=lambda n, total: events.append((n, total))
    )
    assert client.started == [URLS[0]]
    entries = {row["url"]: row for row in result["results"]}
    assert entries[URLS[0]]["ok"]
    assert all(not entries[url]["ok"] and entries[url]["error"] for url in bad)
    assert events == [(i, 8) for i in range(1, 9)]
    assert result["count"] == 8
    assert not result["truncated"]


async def test_progress_cancellation_stops_queue_and_drains_active_inspections():
    client = RecordingClient()
    blocked = asyncio.Event()

    async def cancel(done, total):
        raise asyncio.CancelledError

    async def inspect(site, url):
        client.started.append(url)
        if len(client.started) == 1:
            await blocked.wait()
            return {}
        client.active += 1
        try:
            blocked.set()
            await asyncio.Event().wait()
        finally:
            client.active -= 1

    client.inspect_url = inspect
    result = await asyncio.wait_for(
        inspect_urls(client, SITE, URLS[:5], concurrency=2, report_progress=cancel), 2
    )
    assert len(client.started) == 2
    assert client.active == 0
    assert result == {
        "results": [{"url": client.started[0], "ok": True, "inspection": {}}],
        "count": 1,
        "truncated": True,
    }
