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

from typing import Callable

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
    "Google Search Console tools. Reads are open-world and read-only; "
    "writes (add/delete site, submit/delete sitemap) require the operator "
    "to set GSC_ALLOW_WRITE=true (deletes also GSC_ALLOW_DESTRUCTIVE=true) "
    "and support dry_run previews. Failures return isError results with "
    "actionable text — fix the named input or env gate and retry."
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

    mcp = MCPServer(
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
