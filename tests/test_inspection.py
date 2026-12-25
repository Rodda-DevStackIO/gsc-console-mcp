"""Tests for urlInspection.index.inspect (client) + bounded batch helper."""

import asyncio

import httpx
import pytest

from gsc_console_mcp.client import GscApiError, GscClient
from gsc_console_mcp.tools_inspection import inspect_urls

SITE = "sc-domain:devstackio.com"


class FakeCreds:
    def __init__(self, token: str = "tok"):
        self.token = token
        self.valid = True

    def refresh(self, request=None):
        self.valid = True


def make_client(handler) -> tuple[GscClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    c = GscClient(FakeCreds(), transport=httpx.MockTransport(recording), backoff_base=0.0)
    return c, seen


INSPECTION = {
    "inspectionResult": {
        "indexStatusResult": {
            "coverageState": "Submitted and indexed",
            "verdict": "PASS",
            "lastCrawledTime": "2026-12-24",
        }
    }
}


class TestInspectUrl:
    async def test_body_and_url_fidelity(self):
        def handler(request):
            import json
            assert request.method == "POST"
            assert str(request.url).startswith("https://searchconsole.googleapis.com/v1/urlInspection/index:inspect")
            body = json.loads(request.content)
            assert body == {
                "inspectionUrl": "https://www.devstackio.com/",
                "siteUrl": SITE,
                "languageCode": "en-US",
            }
            return httpx.Response(200, json=INSPECTION)

        c, seen = make_client(handler)
        result = await c.inspect_url(SITE, "https://www.devstackio.com/")
        # The client unwraps to the inspectionResult object (plan §Task 4).
        assert result["indexStatusResult"]["verdict"] == "PASS"
        assert len(seen) == 1

    async def test_custom_language_code(self):
        def handler(request):
            import json
            assert json.loads(request.content)["languageCode"] == "de"
            return httpx.Response(200, json=INSPECTION)

        c, _ = make_client(handler)
        await c.inspect_url(SITE, "https://www.devstackio.com/", language_code="de")

    async def test_api_error_propagates(self):
        def handler(request):
            return httpx.Response(400, json={"error": {"message": "NOT_FOUND"}})

        c, _ = make_client(handler)
        with pytest.raises(GscApiError) as excinfo:
            await c.inspect_url(SITE, "https://evil.example.com/x")
        assert excinfo.value.status == 400


class TestInspectUrls:
    async def test_batch_results_shape(self):
        def handler(request):
            import json
            url = json.loads(request.content)["inspectionUrl"]
            return httpx.Response(200, json={"url": url, **INSPECTION})

        c, _ = make_client(handler)
        result = await inspect_urls(c, SITE, ["https://www.devstackio.com/a", "https://www.devstackio.com/b"])
        assert result["count"] == 2
        assert all(r["ok"] for r in result["results"])
        urls_seen = {r["url"] for r in result["results"]}
        assert urls_seen == {"https://www.devstackio.com/a", "https://www.devstackio.com/b"}

    async def test_concurrency_cap_respected(self):
        in_flight = {"now": 0, "max": 0}

        async def slow_handler(request):
            in_flight["now"] += 1
            in_flight["max"] = max(in_flight["max"], in_flight["now"])
            await asyncio.sleep(0.01)
            in_flight["now"] -= 1
            return httpx.Response(200, json=INSPECTION)

        # MockTransport handlers must be sync; simulate concurrency with an
        # async transport instead.
        class AsyncMock(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                return await slow_handler(request)

        creds = FakeCreds()
        c = GscClient(creds, transport=AsyncMock(), backoff_base=0.0)
        urls = [f"https://www.devstackio.com/p{i}" for i in range(12)]
        result = await inspect_urls(c, SITE, urls, concurrency=3)
        assert result["count"] == 12
        assert in_flight["max"] <= 3

    async def test_per_url_error_isolated(self):
        def handler(request):
            import json
            url = json.loads(request.content)["inspectionUrl"]
            if url.endswith("/bad"):
                return httpx.Response(500, json={"error": {"message": "oops"}})
            return httpx.Response(200, json=INSPECTION)

        c, _ = make_client(handler)
        result = await inspect_urls(
            c, SITE, ["https://www.devstackio.com/ok", "https://www.devstackio.com/bad"]
        )
        by_url = {r["url"]: r for r in result["results"]}
        assert by_url["https://www.devstackio.com/ok"]["ok"] is True
        bad = by_url["https://www.devstackio.com/bad"]
        assert bad["ok"] is False
        assert "oops" in bad["error"] or "500" in bad["error"]

    async def test_over_200_raises_value_error(self):
        c, seen = make_client(lambda r: httpx.Response(200, json=INSPECTION))
        urls = [f"https://www.devstackio.com/{i}" for i in range(201)]
        with pytest.raises(ValueError) as excinfo:
            await inspect_urls(c, SITE, urls)
        assert "200" in str(excinfo.value)
        assert seen == []

    async def test_empty_list(self):
        c, seen = make_client(lambda r: httpx.Response(200, json=INSPECTION))
        result = await inspect_urls(c, SITE, [])
        assert result == {"results": [], "count": 0, "truncated": False}
        assert seen == []

    async def test_report_progress_fires_per_url(self):
        def handler(request):
            return httpx.Response(200, json=INSPECTION)

        events: list[tuple[int, int]] = []
        c, _ = make_client(handler)
        await inspect_urls(
            c, SITE, ["https://www.devstackio.com/a", "https://www.devstackio.com/b"],
            report_progress=lambda d, t: events.append((d, t)),
        )
        assert sorted(events) == [(1, 2), (2, 2)]
