"""Tests for gsc_console_mcp.client — sites & sitemaps endpoints over httpx."""

import httpx
import pytest

from gsc_console_mcp import client as client_mod
from gsc_console_mcp.client import GscApiError, GscClient, build_request, encode_site_url


class FakeCreds:
    """Stand-in for service-account credentials: never expired, trivial refresh."""

    def __init__(self, token: str = "tok"):
        self.token = token
        self.valid = True
        self.refreshes = 0

    def refresh(self, request=None):  # noqa: D401 — mirrors google-auth API
        self.refreshes += 1
        self.valid = True


def make_client(handler) -> tuple[GscClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def recording_handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    creds = FakeCreds()
    c = GscClient(creds, transport=httpx.MockTransport(recording_handler), backoff_base=0.0)
    return c, seen


SITE = "sc-domain:devstackio.com"


class TestEncode:
    def test_colon_is_percent_encoded(self):
        assert encode_site_url(SITE) == "sc-domain%3Adevstackio.com"

    def test_https_url_fully_encoded(self):
        assert encode_site_url("https://www.example.com/") == "https%3A%2F%2Fwww.example.com%2F"


class TestBuildRequest:
    def test_dry_run_shape(self):
        req = build_request("PUT", "https://x.test/a", json={"k": 1})
        assert req["method"] == "PUT"
        assert req["url"] == "https://x.test/a"
        assert req["json"] == {"k": 1}


class TestSites:
    async def test_list_sites_hits_sites_endpoint(self):
        def handler(request):
            assert request.method == "GET"
            assert request.url.raw_path.decode() == "/webmasters/v3/sites"
            return httpx.Response(200, json={"siteEntry": [{"siteUrl": SITE}]})

        c, seen = make_client(handler)
        result = await c.list_sites()
        assert result["siteEntry"][0]["siteUrl"] == SITE
        assert len(seen) == 1

    async def test_get_site_encodes_sc_domain_in_path(self):
        def handler(request):
            assert request.url.raw_path.decode() == "/webmasters/v3/sites/sc-domain%3Adevstackio.com"
            return httpx.Response(200, json={"permissionLevel": "siteOwner"})

        c, _ = make_client(handler)
        result = await c.get_site(SITE)
        assert result["permissionLevel"] == "siteOwner"

    async def test_list_sites_sends_bearer_header(self):
        def handler(request):
            assert request.headers["Authorization"] == "Bearer tok"
            return httpx.Response(200, json={})

        c, _ = make_client(handler)
        await c.list_sites()


class TestSitemaps:
    async def test_list_sitemaps_with_index_param(self):
        def handler(request):
            assert request.url.raw_path.decode().split("?")[0] == "/webmasters/v3/sites/sc-domain%3Adevstackio.com/sitemaps"
            assert request.url.params["sitemapIndex"] == "https://x.test/si.xml"
            return httpx.Response(200, json={"sitemap": []})

        c, _ = make_client(handler)
        await c.list_sitemaps(SITE, sitemap_index="https://x.test/si.xml")

    async def test_get_sitemap_encodes_feedpath(self):
        def handler(request):
            assert (
                request.url.raw_path.decode()
                == "/webmasters/v3/sites/sc-domain%3Adevstackio.com/sitemaps/https%3A%2F%2Fwww.devstackio.com%2Fsitemap.xml"
            )
            return httpx.Response(200, json={"path": "x"})

        c, _ = make_client(handler)
        await c.get_sitemap(SITE, "https://www.devstackio.com/sitemap.xml")

    async def test_submit_sitemap_sends_put(self):
        def handler(request):
            assert request.method == "PUT"
            assert request.url.raw_path.decode().endswith("/sitemaps/https%3A%2F%2Fwww.devstackio.com%2Fsitemap.xml")
            return httpx.Response(200, json={})

        c, seen = make_client(handler)
        await c.submit_sitemap(SITE, "https://www.devstackio.com/sitemap.xml")
        assert len(seen) == 1

    async def test_delete_sitemap_sends_delete(self):
        def handler(request):
            assert request.method == "DELETE"
            return httpx.Response(200, json={})

        c, seen = make_client(handler)
        await c.delete_sitemap(SITE, "https://www.devstackio.com/sitemap.xml")
        assert len(seen) == 1


class TestDryRun:
    async def test_dry_run_makes_zero_http_calls(self):
        def handler(request):  # pragma: no cover — must never run
            raise AssertionError("HTTP call made during dry_run")

        c, seen = make_client(handler)
        req = await c.submit_sitemap(SITE, "https://www.devstackio.com/sitemap.xml", dry_run=True)
        assert seen == []
        assert req["method"] == "PUT"
        assert "https%3A%2F%2Fwww.devstackio.com%2Fsitemap.xml" in req["url"]
        req = await c.delete_site(SITE, dry_run=True)
        assert seen == []
        assert req["method"] == "DELETE"
        req = await c.add_site(SITE, dry_run=True)
        assert seen == []
        assert req["method"] == "PUT"


class TestRetriesAndErrors:
    async def test_retries_500_then_succeeds(self):
        calls = {"n": 0}

        def handler(request):
            calls["n"] += 1
            if calls["n"] == 1:
                return httpx.Response(500, json={"error": {"message": "backendError"}})
            return httpx.Response(200, json={"siteEntry": []})

        c, seen = make_client(handler)
        result = await c.list_sites()
        assert result == {"siteEntry": []}
        assert len(seen) == 2

    async def test_persistent_error_raises_gsc_api_error_with_body(self):
        def handler(request):
            return httpx.Response(403, json={"error": {"code": 403, "message": "Not a owner of this property"}})

        c, _ = make_client(handler)
        with pytest.raises(GscApiError) as excinfo:
            await c.list_sites()
        assert excinfo.value.status == 403
        assert "Not a owner of this property" in excinfo.value.body

    async def test_no_retry_on_4xx(self):
        calls = {"n": 0}

        def handler(request):
            calls["n"] += 1
            return httpx.Response(400, json={"error": {"message": "bad"}})

        c, seen = make_client(handler)
        with pytest.raises(GscApiError):
            await c.list_sites()
        assert len(seen) == 1

    async def test_single_401_refreshes_and_retries(self):
        calls = {"n": 0}

        def handler(request):
            calls["n"] += 1
            if calls["n"] == 1:
                return httpx.Response(401, json={"error": {"message": "invalid token"}})
            assert request.headers["Authorization"].startswith("Bearer ")
            return httpx.Response(200, json={"ok": True})

        creds = FakeCreds()
        c = GscClient(creds, transport=httpx.MockTransport(handler), backoff_base=0.0)
        result = await c.list_sites()
        assert result == {"ok": True}
        assert calls["n"] == 2
        assert creds.refreshes == 1

    async def test_401_recovers_with_real_service_account_credentials(self, monkeypatch):
        """Critical fix regression: the 401 branch must force-refresh real
        google-auth credentials (whose `valid` is a read-only property) and
        retry — not crash on property assignment."""
        import json as _json
        from datetime import datetime, timedelta, timezone

        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from google.oauth2 import service_account

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode()
        creds = service_account.Credentials.from_service_account_info(
            {
                "type": "service_account",
                "project_id": "p",
                "private_key_id": "k",
                "private_key": pem,
                "client_email": "t@p.iam.gserviceaccount.com",
                "client_id": "1",
                "token_uri": "https://oauth2.googleapis.com/token",
            },
            scopes=["https://www.googleapis.com/auth/webmasters.readonly"],
        )
        # Pre-set a valid-looking token/expiry so the first bearer_header()
        # does not attempt a real network refresh.
        creds.token = "initial-token"
        creds.expiry = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)

        state = {"n": 0, "refreshed": 0}

        def fake_refresh(request=None):
            state["refreshed"] += 1
            creds.token = "refreshed-token"
            creds.expiry = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)

        monkeypatch.setattr(creds, "refresh", fake_refresh)

        def handler(request):
            state["n"] += 1
            if state["n"] == 1:
                return httpx.Response(401, json={"error": {"message": "invalid token"}})
            assert request.headers["Authorization"] == "Bearer refreshed-token"
            return httpx.Response(200, json={"ok": True})

        c = GscClient(creds, transport=httpx.MockTransport(handler), backoff_base=0.0)
        result = await c.list_sites()
        assert result == {"ok": True}
        assert state["refreshed"] == 1
        assert state["n"] == 2

    async def test_retries_are_capped(self):
        calls = {"n": 0}

        def handler(request):
            calls["n"] += 1
            return httpx.Response(503, json={"error": {"message": "down"}})

        c, seen = make_client(handler)
        with pytest.raises(GscApiError):
            await c.list_sites()
        assert len(seen) == 4  # initial + 3 retries


