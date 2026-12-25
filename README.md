# gsc-console-mcp

Our own **Google Search Console MCP server**, modelled 1:1 on the 10
methods Google actually exposes — no invented reports, no opinions
buried in tool names. Stdio transport, Python, service-account auth.

Design spec: `docs/superpowers/specs/2026-12-25-gsc-console-mcp-design.md`
Implementation plan: `docs/superpowers/plans/2026-12-25-gsc-console-mcp.md`

## What it is / what it is not

**Is:** a thin, endpoint-faithful MCP surface — every tool maps to a
Google API method with full parameters (all search types, the `hour`
dimension, `dataState`, regex filters, 25,000-row pagination), spec-
compliant tool metadata (annotations, output schemas, `isError` results
with actionable text), and safety gates on every write.

**Is not:** a source of Crawl Stats, Links, Core Web Vitals or the
aggregated Page Indexing report — **Google does not offer those through
its public API**, so no MCP server can. Per-URL index status comes from
URL Inspection; everything else must be checked in the Search Console
UI. There is no Indexing-API "ping" here: Google restricts that API to
JobPosting/Video content, and ordinary tool pages are not eligible.

## The 14 tools

| Tool | Google method | Writes? |
|---|---|---|
| `list_sites` | `sites.list` | — |
| `get_site` | `sites.get` | — |
| `add_site` | `sites.add` | ✍ gate |
| `delete_site` | `sites.delete` | ✍✍ gate |
| `list_sitemaps` | `sitemaps.list` | — |
| `get_sitemap` | `sitemaps.get` | — |
| `submit_sitemap` | `sitemaps.submit` | ✍ gate |
| `delete_sitemap` | `sitemaps.delete` | ✍✍ gate |
| `query_search_analytics` | `searchanalytics.query` (one page ≤ 25,000 rows) | — |
| `query_search_analytics_all` | same, auto-paginated (helper; `truncated` flag) | — |
| `inspect_url` | `urlInspection.index.inspect` | — |
| `inspect_urls` | same, bounded batch ≤ 200/call (helper) | — |
| `get_capabilities` | local only | — |
| `doctor` | local only | — |

✍ = needs `GSC_ALLOW_WRITE=true` · ✍✍ = also needs
`GSC_ALLOW_DESTRUCTIVE=true` (dry-run previews included). Every write
tool supports `dry_run=true`, which returns the exact HTTP request with
zero network calls.

**Quotas to respect:** URL Inspection is 2,000 calls/day per property
(600/min) — `inspect_urls` caps concurrency at 10 and 200 URLs per call;
chunk big lists. Analytics rows cap at 25,000 per request; the `_all`
helper paginates with a `max_rows` guard and reports `truncated`.

## Setup (service account — v1 has no OAuth flow)

1. Google Cloud project → enable **Google Search Console API**.
2. IAM & Admin → Service accounts → create (or reuse, e.g.
   `devstackio-indexing-api@…`) → Keys → Add key → JSON.
3. Search Console → your property → Settings → Users and permissions →
   add the service-account email (Owner for writes, Reader for reads).
4. Point the server at the key: `GSC_CREDENTIALS_PATH`.

## Run

```powershell
# from this folder (Windows, uv installed)
uv sync
$env:GSC_CREDENTIALS_PATH = "C:\path\to\service-account.json"
uv run gsc-console-mcp            # stdio server
uv run pytest                     # 63 tests, no network needed
```

## OpenCode config

Add to your project's `opencode.jsonc` under `mcp.servers` — **alongside
or replacing** the incumbent `gsc` entry is your install-time choice:

```jsonc
"gsc2": {
  "type": "local",
  "command": ["uv", "run", "--directory", "C:/path/to/gsc-console-mcp", "gsc-console-mcp"],
  "environment": {
    "GSC_CREDENTIALS_PATH": "C:/path/to/service-account.json",
    "GSC_ALLOW_WRITE": "false",        // "true" to enable write tools
    "GSC_ALLOW_DESTRUCTIVE": "false"   // "true" to also enable deletes
  }
}
```

## Layout

```
src/gsc_console_mcp/
  auth.py            service-account loading + write gates
  client.py          httpx REST client — one method per API endpoint
  mcp_errors.py      tool-boundary error conversion (isError semantics)
  tools_sites.py     sites.list/get/add/delete
  tools_sitemaps.py  sitemaps.list/get/submit/delete
  tools_analytics.py searchanalytics.query + pagination helper
  tools_inspection.py urlInspection + bounded batch helper
  tools_registry.py  analytics/inspection/local tool registration
  server.py          MCPServer wiring, create_server(main)
```

MIT — not affiliated with Google. "Google Search Console" is a
trademark of Google LLC.
