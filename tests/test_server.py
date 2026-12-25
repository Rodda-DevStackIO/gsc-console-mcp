"""Tests for the FastMCP server: tool surface, spec metadata, gates, isError.

Behavior tests run a full JSON-RPC round trip over in-memory streams so
the spec's tool-execution-error semantics (isError:true results with
actionable text) are tested as the client actually sees them. The
connection is an async context manager used *inside each test body*:
anyio cancel scopes must be entered and exited in the same task, which
an async-generator pytest fixture cannot guarantee.
"""

import asyncio
import json
from contextlib import asynccontextmanager

import httpx
import pytest

from gsc_console_mcp.client import GscClient
from gsc_console_mcp.server import create_server

SITE = "sc-domain:devstackio.com"

READ_TOOLS = {
    "list_sites", "get_site", "list_sitemaps", "get_sitemap",
    "query_search_analytics", "query_search_analytics_all",
    "inspect_url", "inspect_urls", "get_capabilities", "doctor",
}
WRITE_TOOLS = {"add_site", "delete_site", "submit_sitemap", "delete_sitemap"}
ALL_TOOLS = READ_TOOLS | WRITE_TOOLS

EXPECTED_ENDPOINTS = [
    "sites.list", "sites.get", "sites.add", "sites.delete",
    "sitemaps.list", "sitemaps.get", "sitemaps.submit", "sitemaps.delete",
    "searchanalytics.query", "urlInspection.index.inspect",
]


class FakeCreds:
    def __init__(self, token: str = "tok"):
        self.token = token
        self.valid = True

    def refresh(self, request=None):
        self.valid = True


def fake_factory(payload=None, calls=None):
    """client_factory(write: bool) -> GscClient over a MockTransport."""

    def handler(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(request)
        return httpx.Response(200, json=payload if payload is not None else {"siteEntry": [{"siteUrl": SITE}]})

    def factory(write: bool) -> GscClient:
        return GscClient(FakeCreds(), transport=httpx.MockTransport(handler), backoff_base=0.0)

    return factory


@asynccontextmanager
async def connected(calls, payload=None, env=None, factory=None):
    """In-memory ClientSession wired to a server with a fake client factory."""
    import os

    import anyio

    from mcp import ClientSession
    from mcp.server.lowlevel.server import InitializationOptions
    from mcp.shared.memory import create_client_server_memory_streams
    from mcp.types import LoggingCapability, ServerCapabilities, ToolsCapability

    saved = {}
    for var in ("GSC_ALLOW_WRITE", "GSC_ALLOW_DESTRUCTIVE", "GSC_CREDENTIALS_PATH"):
        saved[var] = os.environ.pop(var, None)
    for k, v in (env or {}).items():
        os.environ[k] = v

    server = create_server(client_factory=factory or fake_factory(payload=payload, calls=calls))
    init_options = InitializationOptions(
        server_name="gsc-console-mcp",
        server_version="0.1.0",
        capabilities=ServerCapabilities(tools=ToolsCapability(), logging=LoggingCapability()),
    )
    try:
        async with create_client_server_memory_streams() as (client_streams, server_streams):
            async with anyio.create_task_group() as tg:
                tg.start_soon(server._lowlevel_server.run, server_streams[0], server_streams[1], init_options)
                try:
                    async with ClientSession(client_streams[0], client_streams[1]) as client:
                        await client.initialize()
                        yield client
                finally:
                    tg.cancel_scope.cancel()
    finally:
        for var, val in saved.items():
            os.environ.pop(var, None)
            if val is not None:
                os.environ[var] = val


@pytest.fixture()
def calls():
    return []


class TestToolSurface:
    async def test_all_tool_results_and_write_previews(self, calls):
        site = {"site_url": "sc-domain:example.org"}
        sitemap = {**site, "feedpath": "https://example.org/map.xml"}
        dates = {**site, "start_date": "2024-02-29", "end_date": "2024-03-01"}
        args = {
            "doctor": {}, "get_capabilities": {}, "list_sites": {}, "get_site": site,
            "list_sitemaps": site, "get_sitemap": sitemap,
            "query_search_analytics": dates, "query_search_analytics_all": dates,
            "inspect_url": {**site, "inspection_url": "https://example.org/"},
            "inspect_urls": {**site, "urls": ["https://example.org/"]},
            "add_site": site, "delete_site": site,
            "submit_sitemap": sitemap, "delete_sitemap": sitemap,
        }
        env = {"GSC_ALLOW_WRITE": "true", "GSC_ALLOW_DESTRUCTIVE": "true"}
        async with connected(calls, payload={}, env=env) as session:
            assert set(args) == {t.name for t in (await session.list_tools()).tools}
            for name, params in args.items():
                before = len(calls)
                if name in WRITE_TOOLS:
                    refusal = await session.call_tool(name, params)
                    assert refusal.is_error and "confirm" in refusal.content[0].text
                    params = {**params, "dry_run": True}
                result = await session.call_tool(name, params)
                assert not result.is_error and result.structured_content is not None, name
                if name in WRITE_TOOLS | {"doctor", "get_capabilities"}:
                    assert len(calls) == before
                else:
                    assert len(calls) == before + 1

    async def test_shutdown_closes_both_cached_clients(self, calls):
        closed = []

        class Transport(httpx.MockTransport):
            async def aclose(self):
                await asyncio.sleep(0)
                closed.append(self)

        opened = []

        def factory(write):
            transport = Transport(lambda request: httpx.Response(200, json={}))
            opened.append(transport)
            return GscClient(FakeCreds(), transport=transport)

        async with connected(calls, env={"GSC_ALLOW_WRITE": "true"}, factory=factory) as session:
            for name, args in [("list_sites", {}), ("get_site", {"site_url": SITE}),
                               ("add_site", {"site_url": SITE, "dry_run": True})]:
                assert not (await session.call_tool(name, args)).is_error
            assert len(opened) == 2 and not closed
        assert len(closed) == 2 and set(closed) == set(opened)

    @pytest.mark.parametrize("name,args", [
        ("get_site", {"site_url": "sc-domain:example.com/path"}),
        ("get_site", {"site_url": "https:///missing-host"}),
        ("list_sitemaps", {"sitemap_index": "no-url"}),
        ("get_sitemap", {"feedpath": "https://bad host/map.xml"}),
        ("inspect_url", {"inspection_url": "https://"}),
        ("query_search_analytics", {"start_date": "2025-02-29", "end_date": "2025-03-01"}),
        ("query_search_analytics_all", {"start_date": "2025-02-01", "end_date": "2025-02-30"}),
    ])
    async def test_invalid_inputs_stop_before_http(self, calls, name, args):
        async with connected(calls) as session:
            result = await session.call_tool(name, {"site_url": SITE, **args})
            assert result.is_error and not calls
            assert not (await session.call_tool("doctor", {})).is_error

    @pytest.mark.parametrize("status", [400, 403])
    async def test_google_error_preserves_session(self, calls, status):
        def handler(request):
            calls.append(request)
            return httpx.Response(status, json={"error": {"message": "Invalid request"}})

        def factory(write):
            return GscClient(FakeCreds(), transport=httpx.MockTransport(handler))

        async with connected(calls, factory=factory) as session:
            result = await session.call_tool("list_sites", {})
            assert result.is_error and str(status) in result.content[0].text
            assert len(calls) == 1
            assert not (await session.call_tool("doctor", {})).is_error

    async def test_tool_list_matches_plan(self, calls):
        async with connected(calls) as session:
            tools = await session.list_tools()
            assert {t.name for t in tools.tools} == ALL_TOOLS

    async def test_annotations_per_tool(self, calls):
        async with connected(calls) as session:
            tools = {t.name: t for t in (await session.list_tools()).tools}
            for name in READ_TOOLS - {"doctor", "get_capabilities"}:
                assert tools[name].annotations.read_only_hint is True, name
            assert tools["delete_site"].annotations.destructive_hint is True
            assert tools["delete_sitemap"].annotations.destructive_hint is True
            assert tools["add_site"].annotations.destructive_hint is False
            assert tools["submit_sitemap"].annotations.destructive_hint is False
            assert tools["submit_sitemap"].annotations.idempotent_hint is True
            assert tools["delete_site"].annotations.idempotent_hint is True
            for name in ("doctor", "get_capabilities"):
                assert tools[name].annotations.open_world_hint is False, name
                assert tools[name].annotations.read_only_hint is True, name
            for name in ALL_TOOLS - {"doctor", "get_capabilities"}:
                assert tools[name].annotations.open_world_hint is True, name

    async def test_every_tool_has_output_schema(self, calls):
        async with connected(calls) as session:
            tools = await session.list_tools()
            for t in tools.tools:
                assert t.output_schema, f"{t.name} has no outputSchema (Review Focus #7)"


class TestLocalTools:
    async def test_doctor_shape_and_no_network(self, calls):
        async with connected(calls) as session:
            res = await session.call_tool("doctor", {})
            assert res.is_error is False
            body = json.loads(res.content[0].text)
            assert body["auth_mode"] == "service_account"
            assert body["allow_write"] is False
            assert body["tool_count"] == 14
            assert calls == []

    async def test_doctor_reflects_env_flags(self, calls):
        async with connected(calls, env={"GSC_ALLOW_WRITE": "true"}) as session:
            res = await session.call_tool("doctor", {})
            body = json.loads(res.content[0].text)
            assert body["allow_write"] is True
            assert calls == []

    async def test_get_capabilities_lists_endpoints(self, calls):
        async with connected(calls) as session:
            res = await session.call_tool("get_capabilities", {})
            assert res.is_error is False
            body = json.loads(res.content[0].text)
            assert set(body["tools"]) == ALL_TOOLS
            assert body["endpoints"] == EXPECTED_ENDPOINTS
            assert calls == []

    async def test_nothing_written_to_stdout(self, calls, capfd):
        async with connected(calls) as session:
            await session.call_tool("doctor", {})
        captured = capfd.readouterr()
        assert captured.out == ""


class TestGates:
    async def test_write_without_flag_is_iserror_naming_the_var(self, calls):
        async with connected(calls) as session:
            res = await session.call_tool(
                "submit_sitemap", {"site_url": SITE, "feedpath": "https://www.devstackio.com/sitemap.xml"}
            )
            assert res.is_error is True  # Review Focus #6
            assert "GSC_ALLOW_WRITE" in res.content[0].text
            assert calls == []

    async def test_add_site_without_flag_is_iserror(self, calls):
        async with connected(calls) as session:
            res = await session.call_tool("add_site", {"site_url": SITE})
            assert res.is_error is True
            assert "GSC_ALLOW_WRITE" in res.content[0].text
            assert calls == []

    async def test_delete_dryrun_requires_destructive_flag(self, calls):
        async with connected(calls, env={"GSC_ALLOW_WRITE": "true"}) as session:
            res = await session.call_tool(
                "delete_sitemap", {"site_url": SITE, "feedpath": "https://x.test/s.xml", "dry_run": True}
            )
            assert res.is_error is True
            assert "GSC_ALLOW_DESTRUCTIVE" in res.content[0].text
            assert calls == []

    async def test_write_without_confirm_is_iserror_naming_confirm_and_user(self, calls):
        """Owner-requested permission model: env flag alone is not enough —
        the agent must have asked the user and pass confirm=true."""
        async with connected(calls, env={"GSC_ALLOW_WRITE": "true"}) as session:
            res = await session.call_tool(
                "submit_sitemap", {"site_url": SITE, "feedpath": "https://www.devstackio.com/sitemap.xml"}
            )
            assert res.is_error is True
            text = res.content[0].text
            assert "confirm" in text.lower()
            assert "user" in text.lower()
            assert calls == []

    async def test_write_with_confirm_executes(self, calls):
        async with connected(calls, env={"GSC_ALLOW_WRITE": "true"}) as session:
            res = await session.call_tool(
                "submit_sitemap",
                {"site_url": SITE, "feedpath": "https://www.devstackio.com/sitemap.xml", "confirm": True},
            )
            assert res.is_error is False
            assert len(calls) == 1
            assert calls[0].method == "PUT"

    async def test_add_site_without_confirm_refuses(self, calls):
        async with connected(calls, env={"GSC_ALLOW_WRITE": "true"}) as session:
            res = await session.call_tool("add_site", {"site_url": SITE})
            assert res.is_error is True
            assert "confirm" in res.content[0].text.lower()
            assert calls == []

    async def test_delete_needs_destructive_env_and_confirm(self, calls):
        env = {"GSC_ALLOW_WRITE": "true", "GSC_ALLOW_DESTRUCTIVE": "true"}
        async with connected(calls, env=env) as session:
            res = await session.call_tool(
                "delete_sitemap", {"site_url": SITE, "feedpath": "https://x.test/s.xml"}
            )
            assert res.is_error is True
            assert "confirm" in res.content[0].text.lower()
            assert calls == []
            res2 = await session.call_tool(
                "delete_sitemap",
                {"site_url": SITE, "feedpath": "https://x.test/s.xml", "confirm": True},
            )
            assert res2.is_error is False
            assert len(calls) == 1
            assert calls[0].method == "DELETE"

    async def test_validation_reported_before_confirm_refusal(self, calls):
        """A malformed URL is a fixable input error, not a permission refusal."""
        async with connected(calls, env={"GSC_ALLOW_WRITE": "true"}) as session:
            res = await session.call_tool("submit_sitemap", {"site_url": SITE, "feedpath": "nope.xml"})
            assert res.is_error is True
            text = res.content[0].text.lower()
            assert "feedpath" in text
            assert "confirm" not in text

    async def test_submit_dryrun_ok_with_flags_zero_http(self, calls):
        async with connected(calls, env={"GSC_ALLOW_WRITE": "true"}) as session:
            res = await session.call_tool(
                "submit_sitemap",
                {"site_url": SITE, "feedpath": "https://www.devstackio.com/sitemap.xml", "dry_run": True},
            )
            assert res.is_error is False
            body = json.loads(res.content[0].text)
            assert body["data"]["method"] == "PUT"
            assert "https%3A%2F%2Fwww.devstackio.com%2Fsitemap.xml" in body["data"]["url"]
            assert calls == []


class TestReadTools:
    async def test_list_sites_roundtrip(self, calls):
        async with connected(calls) as session:
            res = await session.call_tool("list_sites", {})
            assert res.is_error is False
            body = json.loads(res.content[0].text)
            assert body["endpoint"] == "sites.list"
            assert body["data"]["siteEntry"][0]["siteUrl"] == SITE
            assert len(calls) == 1
            assert calls[0].method == "GET"

    async def test_get_site_sends_request(self, calls):
        async with connected(calls) as session:
            res = await session.call_tool("get_site", {"site_url": SITE})
            assert res.is_error is False
            assert len(calls) == 1
            assert "sc-domain%3Adevstackio.com" in calls[0].url.raw_path.decode()

    async def test_bad_siteurl_is_iserror_with_actionable_text(self, calls):
        async with connected(calls) as session:
            res = await session.call_tool("get_site", {"site_url": "not-a-url"})
            assert res.is_error is True
            text = res.content[0].text
            assert "sc-domain:" in text and "https://" in text
            assert calls == []

    async def test_query_analytics_roundtrip(self, calls):
        async with connected(calls) as session:
            res = await session.call_tool(
                "query_search_analytics",
                {"site_url": SITE, "start_date": "2026-12-01", "end_date": "2026-12-07", "dimensions": ["date"]},
            )
            assert res.is_error is False
            assert len(calls) == 1
            assert calls[0].url.raw_path.decode().endswith("/searchAnalytics/query")

    async def test_query_analytics_all_emits_progress(self, calls):
        """Review Focus / spec §5: with a client progress token, the
        paginated helper must emit notifications/progress (Important #2)."""
        payload = {"rows": [{"keys": ["2026-12-01"], "clicks": 0, "impressions": 1, "ctr": 0.0, "position": 5.0}]}
        events = []

        async with connected(calls, payload=payload) as session:
            res = await session.call_tool(
                "query_search_analytics_all",
                {"site_url": SITE, "start_date": "2026-12-01", "end_date": "2026-12-07"},
                progress_callback=lambda p, t, m=None: events.append((p, t)),
            )
            assert res.is_error is False
            assert res.structured_content is not None
        assert events, "no notifications/progress reached the client"

    async def test_inspect_urls_per_url_error_survives_tool_boundary(self, calls):
        """Important #3: batch inspection errors are per-URL, never fail
        the call, and survive the real tool boundary."""

        def handler(request: httpx.Request) -> httpx.Response:
            import json as _json

            calls.append(request)
            body = _json.loads(request.content)
            if body["inspectionUrl"].endswith("/bad"):
                return httpx.Response(500, json={"error": {"message": "quota"}})
            return httpx.Response(200, json={"inspectionResult": {"indexStatusResult": {"verdict": "PASS"}}})

        def factory(write: bool) -> GscClient:
            return GscClient(FakeCreds(), transport=httpx.MockTransport(handler), backoff_base=0.0)

        from gsc_console_mcp.server import create_server as _cs

        server = _cs(client_factory=factory)
        import anyio

        from mcp import ClientSession
        from mcp.server.lowlevel.server import InitializationOptions
        from mcp.shared.memory import create_client_server_memory_streams
        from mcp.types import LoggingCapability, ServerCapabilities, ToolsCapability

        init_options = InitializationOptions(
            server_name="gsc-console-mcp",
            server_version="0.1.0",
            capabilities=ServerCapabilities(tools=ToolsCapability(), logging=LoggingCapability()),
        )
        async with create_client_server_memory_streams() as (client_streams, server_streams):
            async with anyio.create_task_group() as tg:
                tg.start_soon(server._lowlevel_server.run, server_streams[0], server_streams[1], init_options)
                try:
                    async with ClientSession(client_streams[0], client_streams[1]) as client:
                        await client.initialize()
                        res = await client.call_tool(
                            "inspect_urls",
                            {
                                "site_url": SITE,
                                "urls": ["https://www.devstackio.com/ok", "https://www.devstackio.com/bad"],
                            },
                        )
                        assert res.is_error is False
                        body = res.structured_content
                        by_url = {r["url"]: r for r in body["results"]}
                        assert by_url["https://www.devstackio.com/ok"]["ok"] is True
                        assert by_url["https://www.devstackio.com/bad"]["ok"] is False
                        assert "quota" in by_url["https://www.devstackio.com/bad"]["error"]
                finally:
                    tg.cancel_scope.cancel()

    async def test_inspect_url_roundtrip(self, calls):
        async with connected(calls) as session:
            res = await session.call_tool(
                "inspect_url", {"site_url": SITE, "inspection_url": "https://www.devstackio.com/"}
            )
            assert res.is_error is False
            assert len(calls) == 1
            assert str(calls[0].url).startswith("https://searchconsole.googleapis.com/v1/urlInspection/index:inspect")
