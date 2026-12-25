"""Site-property tools: list_sites, get_site, add_site, delete_site.

Each tool maps 1:1 to a Google Search Console API method
(sites.list / sites.get / sites.add / sites.delete). Write tools are
gated by ``auth.require_write`` before any client is touched; deletes
need the destructive gate even for dry-run previews.
"""

from __future__ import annotations

from typing import Any

from typing_extensions import TypedDict

from .validation import is_http_url

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from . import auth
from .client import GscClient
from .mcp_errors import guarded


class SiteResult(TypedDict):
    endpoint: str
    data: dict[str, Any]


_READ = ToolAnnotations(read_only_hint=True, open_world_hint=True)
_ADD = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True
)
_DELETE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=True
)


def register(mcp: MCPServer, get_client) -> None:
    """Register the four sites tools. ``get_client(write: bool) -> GscClient``."""

    @mcp.tool(
        name="list_sites",
        title="List Search Console properties",
        description="GET /webmasters/v3/sites — all properties the signed-in account can access, with permission levels. Read-only.",
        annotations=_READ,
    )
    @guarded
    async def list_sites() -> SiteResult:
        client = get_client(False)
        data = await client.list_sites()
        return {"endpoint": "sites.list", "data": data}

    @mcp.tool(
        name="get_site",
        title="Get one Search Console property",
        description="GET /webmasters/v3/sites/{siteUrl} — verification and ownership details for one property. siteUrl is the exact property URL, e.g. 'sc-domain:example.com' or 'https://www.example.com/'. Read-only.",
        annotations=_READ,
    )
    @guarded
    async def get_site(site_url: str) -> SiteResult:
        _check_site_url(site_url)
        client = get_client(False)
        data = await client.get_site(site_url)
        return {"endpoint": "sites.get", "data": data}

    @mcp.tool(
        name="add_site",
        title="Add a Search Console property",
        description=(
            "PUT /webmasters/v3/sites/{siteUrl} — add a property to the account. WRITE. "
            "Requires GSC_ALLOW_WRITE=true AND explicit user approval: ASK the user first, "
            "then pass confirm=true only after they say yes. Idempotent. "
            "dry_run=true previews the exact request (no approval needed, changes nothing)."
        ),
        annotations=_ADD,
    )
    @guarded
    async def add_site(site_url: str, dry_run: bool = False, confirm: bool = False) -> SiteResult:
        auth.require_write()
        _check_site_url(site_url)
        if not dry_run:
            auth.require_confirm(confirm, "add_site", site_url)
        client = get_client(True)
        data = await client.add_site(site_url, dry_run=dry_run)
        return {"endpoint": "sites.add", "data": data}

    @mcp.tool(
        name="delete_site",
        title="Remove a Search Console property",
        description=(
            "DELETE /webmasters/v3/sites/{siteUrl} — remove a property from the account. "
            "DESTRUCTIVE WRITE. Requires GSC_ALLOW_WRITE=true AND GSC_ALLOW_DESTRUCTIVE=true "
            "(dry-run included) AND explicit user approval: ASK the user first, then pass "
            "confirm=true only after they say yes. Idempotent."
        ),
        annotations=_DELETE,
    )
    @guarded
    async def delete_site(site_url: str, dry_run: bool = False, confirm: bool = False) -> SiteResult:
        auth.require_write(destructive=True)
        _check_site_url(site_url)
        if not dry_run:
            auth.require_confirm(confirm, "delete_site", site_url)
        client = get_client(True)
        data = await client.delete_site(site_url, dry_run=dry_run)
        return {"endpoint": "sites.delete", "data": data}


def _check_site_url(site_url: str) -> None:
    """Reject malformed siteUrls before any HTTP call, with a fix-it message."""
    from mcp.server.mcpserver.exceptions import ToolError

    if site_url.startswith("sc-domain:"):
        labels = site_url.removeprefix("sc-domain:").split(".")
        ok = all(label and label.replace("-", "").isalnum()
                 and not label.startswith("-") and not label.endswith("-") for label in labels)
    else:
        ok = is_http_url(site_url)
    if not ok:
        raise ToolError(
            f"Invalid siteUrl {site_url!r}: expected a domain property "
            "(sc-domain:example.com) or a URL-prefix property (https://www.example.com/)."
        )
