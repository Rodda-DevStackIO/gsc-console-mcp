"""Tests for searchanalytics.query (client) + the paginated helper."""

import asyncio

import httpx
import pytest

from gsc_console_mcp.client import GscClient
from gsc_console_mcp.tools_analytics import Filter, query_search_analytics_all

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


def rows(n: int) -> dict:
    return {"rows": [{"keys": [f"q{i}"], "clicks": 1, "impressions": 2, "ctr": 0.5, "position": 3.0} for i in range(n)]}


class TestQuerySearchAnalytics:
    async def test_body_fidelity_hourly_datastate_regex(self):
        def handler(request):
            import json
            body = json.loads(request.content)
            assert request.url.path.endswith("/searchAnalytics/query") or request.url.raw_path.decode().endswith("/searchAnalytics/query")
            assert body["startDate"] == "2026-01-01"
            assert body["endDate"] == "2026-01-31"
            assert body["dimensions"] == ["date", "hour"]
            assert body["dataState"] == "hourly_all"
            assert body["type"] == "web"
            assert body["aggregationType"] == "auto"
            assert body["dimensionFilterGroups"] == [
                {"filters": [{"dimension": "query", "operator": "includingRegex", "expression": "^uuid.*"}]}
            ]
            assert body["rowLimit"] == 500
            assert body["startRow"] == 500
            return httpx.Response(200, json=rows(3))

        c, _ = make_client(handler)
        filters: list[Filter] = [{"dimension": "query", "operator": "includingRegex", "expression": "^uuid.*"}]
        result = await c.query_search_analytics(
            SITE,
            start_date="2026-01-01",
            end_date="2026-01-31",
            dimensions=["date", "hour"],
            dimension_filter_groups=filters,
            aggregation_type="auto",
            data_state="hourly_all",
            row_limit=500,
            start_row=500,
        )
        assert len(result["rows"]) == 3

    async def test_omits_none_optionals(self):
        def handler(request):
            import json
            body = json.loads(request.content)
            assert "dataState" not in body
            assert "aggregationType" not in body
            assert "dimensions" not in body
            assert "dimensionFilterGroups" not in body
            return httpx.Response(200, json=rows(0))

        c, _ = make_client(handler)
        await c.query_search_analytics(SITE, start_date="2026-01-01", end_date="2026-01-02")

    async def test_row_limit_clamped_to_25000(self):
        def handler(request):
            import json
            assert json.loads(request.content)["rowLimit"] == 25000
            return httpx.Response(200, json=rows(0))

        c, _ = make_client(handler)
        await c.query_search_analytics(SITE, start_date="2026-01-01", end_date="2026-01-02", row_limit=99999)

    async def test_row_limit_clamped_to_min_1(self):
        def handler(request):
            import json
            assert json.loads(request.content)["rowLimit"] == 1
            return httpx.Response(200, json=rows(0))

        c, _ = make_client(handler)
        await c.query_search_analytics(SITE, start_date="2026-01-01", end_date="2026-01-02", row_limit=0)


class TestPaginatedHelper:
    async def test_merges_three_pages_not_truncated(self):
        sizes = iter([25000, 25000, 7])

        def handler(request):
            import json
            start = json.loads(request.content)["startRow"]
            n = next(sizes)
            return httpx.Response(200, json=rows(n))

        c, seen = make_client(handler)
        result = await query_search_analytics_all(c, SITE, start_date="2026-01-01", end_date="2026-12-31")
        assert result["truncated"] is False
        assert result["pages_fetched"] == 3
        assert len(result["rows"]) == 50007
        assert len(seen) == 3

    async def test_max_rows_cap_truncated(self):
        def handler(request):
            return httpx.Response(200, json=rows(25000))

        c, seen = make_client(handler)
        result = await query_search_analytics_all(
            c, SITE, start_date="2026-01-01", end_date="2026-12-31", max_rows=30000
        )
        assert result["truncated"] is True
        assert len(result["rows"]) == 30000
        assert len(seen) == 2  # page 2 is capped to the remaining 5000 requested

    async def test_empty_first_page(self):
        def handler(request):
            return httpx.Response(200, json={"rows": []})

        c, _ = make_client(handler)
        result = await query_search_analytics_all(c, SITE, start_date="2026-01-01", end_date="2026-01-02")
        assert result == {"rows": [], "truncated": False, "pages_fetched": 1}

    async def test_timeout_returns_partial_truncated(self):
        def handler(request):
            return httpx.Response(200, json=rows(25000))

        c, seen = make_client(handler)
        result = await query_search_analytics_all(
            c, SITE, start_date="2026-01-01", end_date="2026-12-31", timeout_s=0.0
        )
        assert result["truncated"] is True
        assert len(result["rows"]) == 25000
        assert len(seen) == 1

    async def test_cancellation_stops_loop_keeps_progress(self):
        sizes = iter([25000, 25000, 7])

        def handler(request):
            n = next(sizes)
            return httpx.Response(200, json=rows(n))

        calls = {"n": 0}

        def report(done: int, total: int):
            calls["n"] += 1
            if calls["n"] == 2:
                raise asyncio.CancelledError()

        c, seen = make_client(handler)
        result = await query_search_analytics_all(
            c, SITE, start_date="2026-01-01", end_date="2026-12-31", report_progress=report
        )
        assert result["truncated"] is True
        assert len(result["rows"]) == 25000  # page-1 rows kept
        assert len(seen) == 2

    async def test_report_progress_called_per_page(self):
        sizes = iter([25000, 7])

        def handler(request):
            return httpx.Response(200, json=rows(next(sizes)))

        events: list[tuple[int, int]] = []
        c, _ = make_client(handler)
        await query_search_analytics_all(
            c, SITE, start_date="2026-01-01", end_date="2026-12-31",
            report_progress=lambda d, t: events.append((d, t)),
        )
        assert events == [(1, 25000), (2, 25007)]
