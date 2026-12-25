"""gsc-console-mcp — Google Search Console MCP server (stdio).

Endpoint-faithful tool surface over the 10 public GSC API methods
(see ENDPOINTS), plus two labelled helpers. Spec-compliant server
design (spec §"MCP server design"): ToolAnnotations on every tool,
outputSchema via TypedDict return types, tool-execution errors as
isError results (mcp_errors.guarded), nothing on stdout except JSON-RPC,
progress/cancellation wired for the long-running helpers.

Auth is service-account only (GSC_CREDENTIALS_PATH). Writes are gated
by GSC_ALLOW_WRITE / GSC_ALLOW_DESTRUCTIVE env flags.
"""

from __future__ import annotations

from contextlib import AsyncExitStack, asynccontextmanager
from typing import Callable

from anyio import CancelScope
from mcp.server.mcpserver import MCPServer

from . import __version__, auth, tools_registry, tools_sitemaps, tools_sites
from .client import GscClient

#: The 10 Google Search Console API methods this server covers, 1:1.
ENDPOINTS: list[str] = [
    "sites.list",
    "sites.get",
    "sites.add",
    "sites.delete",
    "sitemaps.list",
    "sitemaps.get",
    "sitemaps.submit",
    "sitemaps.delete",
    "searchanalytics.query",
    "urlInspection.index.inspect",
]

TOOL_NAMES: list[str] = [
    "list_sites",
    "get_site",
    "add_site",
    "delete_site",
    "list_sitemaps",
    "get_sitemap",
    "submit_sitemap",
    "delete_sitemap",
    "query_search_analytics",
    "query_search_analytics_all",
    "inspect_url",
    "inspect_urls",
    "get_capabilities",
    "doctor",
]

_INSTRUCTIONS = (
    "Google Search Console tools. Reads are open-world and read-only. "
    "Writes (add_site, delete_site, submit_sitemap, delete_sitemap) have TWO "
    "gates: (1) the operator's env switch — GSC_ALLOW_WRITE=true (deletes "
    "also GSC_ALLOW_DESTRUCTIVE=true); (2) the USER's per-action approval — "
    "always ASK the user before a write and pass confirm=true only after "
    "they say yes; the call is refused without it. Use dry_run=true to "
    "preview the exact request before asking. Failures return isError "
    "results with actionable text — fix the named input, gate, or missing "
    "approval and retry."
)


def create_server(client_factory: Callable[[bool], GscClient] | None = None) -> MCPServer:
    """Build the MCP server. ``client_factory(write) -> GscClient`` is injectable for tests."""
    cache: dict[bool, GscClient] = {}

    def get_client(write: bool) -> GscClient:
        if write not in cache:
            if client_factory is not None:
                cache[write] = client_factory(write)
            else:
                creds = auth.load_credentials(None, write=write)
                cache[write] = GscClient(creds)
        return cache[write]

    @asynccontextmanager
    async def lifespan(server):
        try:
            yield
        finally:
            # A disconnected client can already have cancelled the server task.
            with CancelScope(shield=True):
                async with AsyncExitStack() as cleanup:
                    for client in cache.values():
                        cleanup.push_async_callback(client.aclose)
                    cache.clear()

    mcp = MCPServer(
        lifespan=lifespan,
        name="gsc-console-mcp",
        version=__version__,
        instructions=_INSTRUCTIONS,
    )
    tools_sites.register(mcp, get_client)
    tools_sitemaps.register(mcp, get_client)
    tools_registry.register(mcp, get_client)
    return mcp


def main() -> None:
    """Console-script entrypoint: run over stdio."""
    create_server().run(transport="stdio")


if __name__ == "__main__":
    main()
