"""Sitemap tools: list_sitemaps, get_sitemap, submit_sitemap, delete_sitemap.

1:1 with sitemaps.list / sitemaps.get / sitemaps.submit /
sitemaps.delete. Writes gated; deletes need the destructive gate even
for dry-run previews.
"""

from __future__ import annotations

from typing import Any

from typing_extensions import TypedDict

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from . import auth
from .mcp_errors import guarded
from .tools_sites import _check_site_url
from .validation import is_http_url


class SitemapResult(TypedDict):
    endpoint: str
    data: dict[str, Any]


_READ = ToolAnnotations(read_only_hint=True, open_world_hint=True)
_SUBMIT = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True
)
_DELETE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=True
)


def _check_feedpath(feedpath: str) -> None:
    from mcp.server.mcpserver.exceptions import ToolError

    if not is_http_url(feedpath):
        raise ToolError(
            f"Invalid feedpath {feedpath!r}: expected the full sitemap URL, "
            "e.g. https://www.example.com/sitemap.xml"
        )


def register(mcp: MCPServer, get_client) -> None:
    """Register the four sitemaps tools."""

    @mcp.tool(
        name="list_sitemaps",
        title="List sitemaps for a property",
        description="GET /webmasters/v3/sites/{siteUrl}/sitemaps — submitted sitemaps with status, URL counts, errors, warnings. Optional sitemapIndex lists a sitemap index's children. Read-only.",
        annotations=_READ,
    )
    @guarded
    async def list_sitemaps(site_url: str, sitemap_index: str | None = None) -> SitemapResult:
        _check_site_url(site_url)
        if sitemap_index is not None and not is_http_url(sitemap_index):
            raise ValueError("Invalid sitemap_index: expected the full sitemap index URL.")
        client = get_client(False)
        data = await client.list_sitemaps(site_url, sitemap_index=sitemap_index)
        return {"endpoint": "sitemaps.list", "data": data}

    @mcp.tool(
        name="get_sitemap",
        title="Get one sitemap's details",
        description="GET /webmasters/v3/sites/{siteUrl}/sitemaps/{feedpath} — processing status, last submitted/downloaded, errors, warnings, submitted-vs-indexed counts. Read-only.",
        annotations=_READ,
    )
    @guarded
    async def get_sitemap(site_url: str, feedpath: str) -> SitemapResult:
        _check_site_url(site_url)
        _check_feedpath(feedpath)
        client = get_client(False)
        data = await client.get_sitemap(site_url, feedpath)
        return {"endpoint": "sitemaps.get", "data": data}

    @mcp.tool(
        name="submit_sitemap",
        title="Submit or resubmit a sitemap",
        description=(
            "PUT /webmasters/v3/sites/{siteUrl}/sitemaps/{feedpath} — submit a sitemap for "
            "processing. WRITE. Requires GSC_ALLOW_WRITE=true AND explicit user approval: "
            "ASK the user first, then pass confirm=true only after they say yes. Idempotent. "
            "dry_run=true previews the exact request (no approval needed, changes nothing)."
        ),
        annotations=_SUBMIT,
    )
    @guarded
    async def submit_sitemap(
        site_url: str, feedpath: str, dry_run: bool = False, confirm: bool = False
    ) -> SitemapResult:
        auth.require_write()
        _check_site_url(site_url)
        _check_feedpath(feedpath)
        if not dry_run:
            auth.require_confirm(confirm, "submit_sitemap", feedpath)
        client = get_client(True)
        data = await client.submit_sitemap(site_url, feedpath, dry_run=dry_run)
        return {"endpoint": "sitemaps.submit", "data": data}

    @mcp.tool(
        name="delete_sitemap",
        title="Remove a sitemap submission",
        description=(
            "DELETE /webmasters/v3/sites/{siteUrl}/sitemaps/{feedpath} — unsubmit a sitemap "
            "(already-indexed pages stay indexed). DESTRUCTIVE WRITE. Requires "
            "GSC_ALLOW_WRITE=true AND GSC_ALLOW_DESTRUCTIVE=true (dry-run included) AND "
            "explicit user approval: ASK the user first, then pass confirm=true only after "
            "they say yes. Idempotent."
        ),
        annotations=_DELETE,
    )
    @guarded
    async def delete_sitemap(
        site_url: str, feedpath: str, dry_run: bool = False, confirm: bool = False
    ) -> SitemapResult:
        auth.require_write(destructive=True)
        _check_site_url(site_url)
        _check_feedpath(feedpath)
        if not dry_run:
            auth.require_confirm(confirm, "delete_sitemap", feedpath)
        client = get_client(True)
        data = await client.delete_sitemap(site_url, feedpath, dry_run=dry_run)
        return {"endpoint": "sitemaps.delete", "data": data}

