"""Thin REST client for the 10 Google Search Console API methods.

Endpoint fidelity lives here: one method per API operation, full
parameters, nothing invented. Reads and writes share the transport;
write gating is enforced in the tool layer (``auth.require_write``),
not here — the client only builds and sends requests.

Error contract (spec §"Error reporting per spec"): non-2xx responses
raise :class:`GscApiError` with the status and the raw response body
preserved, so the tool layer can return them as ``isError:true``
results with actionable text. 429/5xx are retried up to three times
with exponential backoff; a single 401 forces one token refresh and
retry (Review Focus #2).
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any, Mapping
from urllib.parse import quote

import httpx

from .auth import bearer_header

WEBMASTERS_BASE = "https://www.googleapis.com"
SEARCHCONSOLE_BASE = "https://searchconsole.googleapis.com"

MAX_RETRIES = 3  # extra attempts after the initial request (429/5xx only)


class GscApiError(Exception):
    """A Google API call failed. ``body`` is the raw response text."""

    def __init__(self, status: int, body: str, method: str = "", url: str = ""):
        self.status = status
        self.body = body
        self.method = method
        self.url = url
        super().__init__(f"{method} {url} → HTTP {status}: {body[:2000]}")


def encode_site_url(site_url: str) -> str:
    """Percent-encode a siteUrl for a path segment (sc-domain:x → sc-domain%3Ax)."""
    return quote(site_url, safe="")


def build_request(
    method: str,
    url: str,
    *,
    params: Mapping[str, str] | None = None,
    json: Any | None = None,
) -> dict:
    """Pure description of an HTTP request — the dry-run payload shape."""
    req: dict[str, Any] = {"method": method.upper(), "url": url}
    if params:
        req["params"] = dict(params)
    if json is not None:
        req["json"] = json
    return req


class GscClient:
    """Async httpx client over the GSC REST endpoints."""

    def __init__(
        self,
        credentials,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 60.0,
        backoff_base: float = 0.5,
    ):
        self._credentials = credentials
        self._auth_queue = asyncio.Lock()
        self._auth_lock = threading.Lock()
        self._backoff_base = backoff_base
        self._http = httpx.AsyncClient(
            transport=transport,
            timeout=timeout,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    # -- core request machinery -----------------------------------------

    def _headers(self, rejected: str | None) -> dict[str, str]:
        # Hold the lock in the worker: cancellation cannot interrupt a
        # synchronous refresh and leave another worker mutating the token.
        with self._auth_lock:
            # A concurrent request may already have replaced the rejected token.
            if rejected is not None and rejected == f"Bearer {self._credentials.token}":
                import google.auth.transport.requests

                self._credentials.refresh(google.auth.transport.requests.Request())
            return bearer_header(self._credentials)

    async def _do(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        json: Any | None = None,
    ) -> dict:
        refreshed = False
        rejected = None
        attempt = 0
        while True:
            # Queue callers on the loop so cancellation can remove waiters
            # before they submit more synchronous refresh work.
            async with self._auth_queue:
                headers = await asyncio.to_thread(self._headers, rejected)
            rejected = None
            response = await self._http.request(
                method,
                url,
                params=dict(params) if params else None,
                json=json,
                headers=headers,
            )
            status = response.status_code
            if status == 401 and not refreshed:
                refreshed = True
                rejected = headers["Authorization"]
                continue
            if (status == 429 or 500 <= status < 600) and attempt < MAX_RETRIES:
                attempt += 1
                await asyncio.sleep(self._backoff_base * (2 ** (attempt - 1)))
                continue
            if not 200 <= status < 300:
                raise GscApiError(status, response.text, method, url)
            if not response.content:
                return {}
            try:
                result = response.json()
            except ValueError as exc:
                raise GscApiError(status, response.text, method, url) from exc
            if not isinstance(result, dict):
                raise GscApiError(status, response.text, method, url)
            return result

    # -- sites ------------------------------------------------------------

    async def list_sites(self) -> dict:
        """GET /webmasters/v3/sites"""
        return await self._do("GET", f"{WEBMASTERS_BASE}/webmasters/v3/sites")

    async def get_site(self, site_url: str) -> dict:
        """GET /webmasters/v3/sites/{siteUrl}"""
        return await self._do("GET", f"{WEBMASTERS_BASE}/webmasters/v3/sites/{encode_site_url(site_url)}")

    async def add_site(self, site_url: str, *, dry_run: bool = False) -> dict:
        """PUT /webmasters/v3/sites/{siteUrl}"""
        url = f"{WEBMASTERS_BASE}/webmasters/v3/sites/{encode_site_url(site_url)}"
        if dry_run:
            return build_request("PUT", url)
        return await self._do("PUT", url)

    async def delete_site(self, site_url: str, *, dry_run: bool = False) -> dict:
        """DELETE /webmasters/v3/sites/{siteUrl}"""
        url = f"{WEBMASTERS_BASE}/webmasters/v3/sites/{encode_site_url(site_url)}"
        if dry_run:
            return build_request("DELETE", url)
        return await self._do("DELETE", url)

    # -- sitemaps ------------------------------------------------------------

    async def list_sitemaps(self, site_url: str, sitemap_index: str | None = None) -> dict:
        """GET /webmasters/v3/sites/{siteUrl}/sitemaps[?sitemapIndex=]"""
        url = f"{WEBMASTERS_BASE}/webmasters/v3/sites/{encode_site_url(site_url)}/sitemaps"
        params = {"sitemapIndex": sitemap_index} if sitemap_index else None
        return await self._do("GET", url, params=params)

    async def get_sitemap(self, site_url: str, feedpath: str) -> dict:
        """GET /webmasters/v3/sites/{siteUrl}/sitemaps/{feedpath}"""
        url = (
            f"{WEBMASTERS_BASE}/webmasters/v3/sites/{encode_site_url(site_url)}"
            f"/sitemaps/{quote(feedpath, safe='')}"
        )
        return await self._do("GET", url)

    async def submit_sitemap(self, site_url: str, feedpath: str, *, dry_run: bool = False) -> dict:
        """PUT /webmasters/v3/sites/{siteUrl}/sitemaps/{feedpath}"""
        url = (
            f"{WEBMASTERS_BASE}/webmasters/v3/sites/{encode_site_url(site_url)}"
            f"/sitemaps/{quote(feedpath, safe='')}"
        )
        if dry_run:
            return build_request("PUT", url)
        return await self._do("PUT", url)

    async def delete_sitemap(self, site_url: str, feedpath: str, *, dry_run: bool = False) -> dict:
        """DELETE /webmasters/v3/sites/{siteUrl}/sitemaps/{feedpath}"""
        url = (
            f"{WEBMASTERS_BASE}/webmasters/v3/sites/{encode_site_url(site_url)}"
            f"/sitemaps/{quote(feedpath, safe='')}"
        )
        if dry_run:
            return build_request("DELETE", url)
        return await self._do("DELETE", url)

    # -- search analytics ---------------------------------------------------

    async def query_search_analytics(
        self,
        site_url: str,
        *,
        start_date: str,
        end_date: str,
        dimensions: list[str] | None = None,
        search_type: str = "web",
        dimension_filter_groups: list | None = None,
        aggregation_type: str | None = None,
        data_state: str | None = None,
        row_limit: int = 25000,
        start_row: int = 0,
    ) -> dict:
        """POST /webmasters/v3/sites/{siteUrl}/searchAnalytics/query

        Full parameter pass-through: ``dimensions`` (incl. ``hour``,
        ``searchAppearance``), ``search_type`` (web/discover/googleNews/
        news/image/video), ``data_state`` (all/final/hourly_all),
        ``aggregation_type``, and dimension filter groups. rowLimit is
        clamped to the API's 1..25,000 range; None optionals are omitted
        from the body.
        """
        body: dict[str, Any] = {
            "startDate": start_date,
            "endDate": end_date,
            "type": search_type,
            "rowLimit": max(1, min(int(row_limit), 25000)),
            "startRow": max(0, int(start_row)),
        }
        if dimensions:
            body["dimensions"] = list(dimensions)
        if dimension_filter_groups:
            groups = []
            for g in dimension_filter_groups:
                # Accept a ready group ({"filters": [...]}) or a flat filter list.
                filters = g["filters"] if isinstance(g, dict) and "filters" in g else [g]
                groups.append({"filters": [dict(f) for f in filters]})
            body["dimensionFilterGroups"] = groups
        if aggregation_type:
            body["aggregationType"] = aggregation_type
        if data_state:
            body["dataState"] = data_state
        url = f"{WEBMASTERS_BASE}/webmasters/v3/sites/{encode_site_url(site_url)}/searchAnalytics/query"
        return await self._do("POST", url, json=body)

    # -- URL inspection -------------------------------------------------------

    async def inspect_url(
        self, site_url: str, inspection_url: str, language_code: str = "en-US"
    ) -> dict:
        """POST https://searchconsole.googleapis.com/v1/urlInspection/index:inspect

        Returns the ``inspectionResult`` object (index status, coverage,
        last crawl, canonicals, robots, rich results). The inspection
        quota is 2,000 calls/day per property (Google docs) — the batch
        helper caps concurrency, not the daily count; callers track that.
        """
        result = await self._do(
            "POST",
            f"{SEARCHCONSOLE_BASE}/v1/urlInspection/index:inspect",
            json={"inspectionUrl": inspection_url, "siteUrl": site_url, "languageCode": language_code},
        )
        return result.get("inspectionResult", result)
