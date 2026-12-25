"""Offline transport regressions using synthetic tokens and responses."""

import asyncio
import threading
from contextlib import asynccontextmanager

import httpx
import pytest

from gsc_console_mcp.client import GscApiError, GscClient


class FakeCredentials:
    def __init__(self, valid=True):
        self.valid = valid
        self.token = "old"
        self.refresh_threads = []

    def refresh(self, request):
        self.refresh_threads.append(threading.get_ident())
        self.token = "new"
        self.valid = True


@asynccontextmanager
async def offline_client(creds, handler):
    client = GscClient(creds, transport=httpx.MockTransport(handler), backoff_base=0)
    try:
        yield client
    finally:
        await client.aclose()


@pytest.mark.parametrize("initially_valid", [False, True])
async def test_expiry_and_401_refresh_off_event_loop(initially_valid):
    creds = FakeCredentials(initially_valid)
    loop_thread = threading.get_ident()

    def handler(request):
        if request.headers["Authorization"] == "Bearer old":
            return httpx.Response(401)
        assert request.headers["Authorization"] == "Bearer new"
        return httpx.Response(200, json={"ok": True})

    async with offline_client(creds, handler) as client:
        assert await client.list_sites() == {"ok": True}
    assert len(creds.refresh_threads) == 1
    assert loop_thread not in creds.refresh_threads


def test_cancelled_waiters_do_not_retry_failed_refresh():
    release = threading.Event()
    attempts = []

    async def scenario():
        started = asyncio.Event()
        loop = asyncio.get_running_loop()

        class Expired(FakeCredentials):
            def refresh(self, request):
                attempts.append(1)
                loop.call_soon_threadsafe(started.set)
                release.wait(timeout=5)
                raise RuntimeError("synthetic refresh failure")

        async with offline_client(Expired(False), lambda request: pytest.fail("unexpected HTTP")) as client:
            tasks = [asyncio.create_task(client.list_sites()) for _ in range(10)]
            try:
                await asyncio.wait_for(started.wait(), timeout=3)
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            finally:
                release.set()

    asyncio.run(scenario())  # Drains the executor before counting refreshes.
    assert len(attempts) == 1


async def test_two_inflight_requests_rejected_for_same_token_share_refresh():
    creds = FakeCredentials()
    both_sent = asyncio.Event()
    rejected = 0

    async def handler(request):
        nonlocal rejected
        if request.headers["Authorization"] == "Bearer old":
            rejected += 1
            if rejected == 2:
                both_sent.set()
            await asyncio.wait_for(both_sent.wait(), timeout=2)
            return httpx.Response(401)
        assert request.headers["Authorization"] == "Bearer new"
        return httpx.Response(200, json={"ok": True})

    async with offline_client(creds, handler) as client:
        results = await asyncio.gather(client.list_sites(), client.list_sites())
    assert results == [{"ok": True}, {"ok": True}]
    assert len(creds.refresh_threads) == 1


async def test_retry_budget_spans_429_all_server_errors_and_refresh():
    creds = FakeCredentials()
    statuses = iter([429, 401, 507, 503, 599])

    def handler(request):
        status = next(statuses)
        return httpx.Response(status, text=f"error {status}")

    async with offline_client(creds, handler) as client:
        with pytest.raises(GscApiError) as caught:
            await client.list_sites()
    assert caught.value.status == 599
    assert caught.value.body == "error 599"
    assert len(creds.refresh_threads) == 1


@pytest.mark.parametrize("status, body", [(302, "{}"), (200, "<html>"), (200, "[]"), (200, "null")])
async def test_unexpected_response_preserves_context(status, body):
    def handler(request):
        return httpx.Response(status, text=body)

    async with offline_client(FakeCredentials(), handler) as client:
        with pytest.raises(GscApiError) as caught:
            await client.list_sites()
    error = caught.value
    assert (error.status, error.body) == (status, body)
    assert error.method == "GET"
    assert error.url.endswith("/webmasters/v3/sites")
