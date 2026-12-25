# gsc-console-mcp — design (Python v1, superseded)

**Size:** project. **Status:** superseded by Rust migration — see
`docs/superpowers/specs/2026-12-25-rust-migration-design.md`.
**Home:** `./gsc-console-mcp/` in the `searchconsole` workspace.

> This document describes the original Python implementation. The project
> was migrated to Rust in December 2026 (branch `rust-migration`, commit
> `2aa1bb0`). The Python reference is preserved on the `python-reference`
> branch at commit `c1670d3`. This spec remains as historical context;
> the authoritative design is the Rust migration spec.

## Intent and why

Build our own Google Search Console MCP server, modelled **1:1 on the
endpoints Google actually exposes**, instead of wrapping another server's
tool opinions. The owner already runs a 23-tool community server
(`mcp-search-console` via `uvx`) and holds a service-account key
(an Owner-level service account on the target domain property), so
the new server reuses that authentication pattern: no browser OAuth
needed for day-to-day use.

## Goals

1. **Endpoint fidelity.** Every live Search Console API method gets a
   tool with full parameter pass-through (no invented subsets):
   - `GET    /webmasters/v3/sites` — sites.list
   - `GET    /webmasters/v3/sites/{siteUrl}` — sites.get
   - `PUT    /webmasters/v3/sites/{siteUrl}` — sites.add *(write)*
   - `DELETE /webmasters/v3/sites/{siteUrl}` — sites.delete *(write)*
   - `GET    /webmasters/v3/sites/{siteUrl}/sitemaps[?sitemapIndex=]` — sitemaps.list
   - `GET    /webmasters/v3/sites/{siteUrl}/sitemaps/{feedpath}` — sitemaps.get
   - `PUT    /webmasters/v3/sites/{siteUrl}/sitemaps/{feedpath}` — sitemaps.submit *(write)*
   - `DELETE /webmasters/v3/sites/{siteUrl}/sitemaps/{feedpath}` — sitemaps.delete *(write)*
   - `POST   /webmasters/v3/sites/{siteUrl}/searchAnalytics/query` — searchanalytics.query
     (all `type` values web/discover/googleNews/news/image/video,
     all dimensions incl. `hour`, `searchAppearance`; `dataState`
     all/final/hourly_all; `aggregationType`; regex filter operators;
     `rowLimit` ≤ 25,000 + `startRow` pagination)
   - `POST   /searchconsole/v1/urlInspection/index:inspect` — urlInspection.index.inspect
     (`inspectionUrl`, `siteUrl`, `languageCode`)
2. **Thin convenience layer, clearly labelled.** Two helpers built on
   the core endpoints (not new Google surface): `query_search_analytics_all`
   (auto-paginates 25,000-row chunks until exhausted) and
   `inspect_urls` (concurrent batch over `inspect`, capped, with
   per-URL error capture). Plus local-only `get_capabilities`/`doctor`.
3. **Safety gates equal to (or stricter than) the incumbent — two
   layers (owner-required, 2026-12-25).** Write tools require
   `GSC_ALLOW_WRITE=true` (deletes additionally
   `GSC_ALLOW_DESTRUCTIVE=true`, dry-run included) **and**, for every
   non-dry_run call, per-action user approval: the tool refuses unless
   `confirm=true` is passed, which the agent may only set after asking
   the user and receiving a yes. The env flags are the operator's
   capability switch; `confirm` records the human's decision for that
   one action — an agent cannot execute a write on its own initiative.
   `dry_run=true` previews the exact request with zero network calls and
   needs no approval (it is the preview shown *before* asking). Reads
   default to the `webmasters.readonly` scope; writes mint a
   `webmasters`-scoped token.
4. **Service-account only (v1, owner-decided).** `GSC_CREDENTIALS_PATH`
   points at the existing service-account JSON key; tokens are minted
   with google-auth. No OAuth `auth` command, no browser flow, no
   local token files in v1. (Builder-check call: destructive tools
   require `GSC_ALLOW_DESTRUCTIVE=true` even for `dry_run` previews —
   the stricter literal reading of the gate.)
5. **Honest errors & quotas.** Google error bodies surface verbatim;
   429/5xx get bounded backoff; batch inspection respects the
   documented 2,000/day-per-site, 600/min inspection quota in its
   concurrency cap (default 10 parallel). No fake-empty successes.

## Non-goals / anti-goals

- **No invented reports.** Crawl Stats, Links, Core Web Vitals and
  the aggregated Page Indexing report are not in the public API;
  no server (ours included) can offer them. Anti-goal: pretending
  otherwise (e.g. polling-inspection “index reports” labelled as
  Google's report).
- **No Indexing API ping in v1.** Google restricts it to
  JobPosting/Video/BroadcastEvent content; our pages are ordinary
  web tools. Revisit only behind a loud warning label.
- **No local history DB in v1** (sync-beyond-16-months is a phase-2
  candidate once core parity works), **no HTTP/hosted mode**
  (stdio only), **no web UI**, **no OAuth sign-in flow in v1**.

## Constraints

- Python ≥ 3.11, stdio transport, `uv`/`uvx` runnable like the
  incumbent (`mcp-search-console`) and `gsc-mcp-full`.
- Dependencies kept minimal: `mcp` (official Python SDK / FastMCP),
  `google-auth`, `httpx`. No `google-api-python-client` (raw REST
  keeps endpoint fidelity visible and auditable).
- Windows-first dev machine (paths with spaces avoided in config
  examples); server itself is portable.

## Approaches considered

| Approach | Trade-off | Verdict |
|---|---|---|
| **A. Endpoint-faithful core + 2 helpers (picked)** | Exactly the owner's stated basis; every parameter reachable; helpers only where the API's paging/quota mechanics demand them. Slightly more tool-schema surface to test. | **Picked** |
| B. Clone `gsc-mcp-full`'s 37-tool feature set (i18n merging, history DB, SEO analyses) | Most tools, but analysis opinions and a SQLite subsystem bury the endpoint mapping; big build before core works. | Rejected for v1; borrow ideas later |
| C. Fork Amin's `mcp-search-console` and extend | Fastest to working, inherits proven shapes; but "ours" becomes a fork with attribution debt and inherited quirks. | Rejected |

## MCP server design (spec 2026-07-28, applied)

Decisions grounded in the Model Context Protocol specification:

1. **ToolAnnotations on every tool.** Reads: `readOnlyHint=true`,
   `openWorldHint=true`. `add_site`/`submit_sitemap`: additive,
   `destructiveHint=false`, `idempotentHint=true` (re-PUT of the same
   sitemap URL has no additional effect). `delete_site`/
   `delete_sitemap`: `destructiveHint=true`, `idempotentHint=true`
   (repeat delete is a no-op/404). `doctor`/`get_capabilities`:
   local-only, `openWorldHint=false`.
2. **Structured content.** Every tool declares an `outputSchema`
   (typed dict) and returns the result as `structuredContent`, plus a
   serialized-JSON TextContent block for backward compatibility, per
   spec. Raw Google payloads are wrapped in a stable envelope
   (`{"endpoint":…, "data":…}`) so the schema never embeds Google's
   optional fields.
3. **Error reporting per spec.** Google API failures, gate refusals,
   validation errors and business errors surface as **tool execution
   errors** — `isError:true` results with actionable messages (e.g.
   “siteUrl must look like sc-domain:example.com or
   https://host/; got X”) — so the LLM can self-correct. Only
   unknown-tool/malformed-request cases remain protocol errors
   (FastMCP handles these). Batch inspection reports per-URL errors
   inside its result, never as a whole-call failure.
4. **Logging discipline.** Nothing is ever written to stdout (stdio
   transport). Diagnostics would go through the MCP `logging`
   capability or stderr. Platform note (reviewer, 2026-12-25): mcp
   2.4.1 deprecates the `logging` capability for the 2026-07-28
   protocol (SEP-2577), so the real server declares `tools` only; the
   implementation never logs, so impact is nil. No prompts, no
   resources in v1 (no GSC API primitive for them).
5. **Long-running calls.** The paginated analytics helper and batch
   inspection accept the MCP context and emit `notifications/progress`
   (pages fetched / URLs done) when the client supplies a progress
   token; both honour `notifications/cancelled` — cancellation must
   stop the loop and free the in-flight asyncio tasks (guaranteed by
   the asyncio.gather+Semaphore implementation).
6. **Tool naming.** `snake_case`, verb-first, Google-method name in
   the docstring for traceability (endpoint fidelity is visible in
   the tool surface: `query_search_analytics` ↔
   `searchAnalytics.query`).

## Structure (builder's call, correctable)

```
gsc-console-mcp/
  pyproject.toml            # uv project, console script gsc-console-mcp
  README.md                 # setup (service account), OpenCode config snippet, tool table
  src/gsc_console_mcp/
    __init__.py
    auth.py                 # credentials loading, token minting (readonly vs full scope)
    client.py               # httpx REST client: 10 endpoint methods, retries, errors
    server.py               # FastMCP app, tool registration, stdio entrypoint
    tools_sites.py  tools_sitemaps.py  tools_analytics.py  tools_inspection.py
  tests/                    # pytest, mocked httpx transport (no network, no key)
```

Tool list (14): `list_sites`, `get_site`, `add_site`✍, `delete_site`✍,
`list_sitemaps`, `get_sitemap`, `submit_sitemap`✍, `delete_sitemap`✍,
`query_search_analytics`, `inspect_url`, `query_search_analytics_all`,
`inspect_urls`, `get_capabilities`, `doctor`. (✍ = write gate + dry-run.)

## Testing

- Unit tests mock the HTTP transport: request shape per endpoint
  (method, path encoding for `sc-domain:` siteUrls, query params,
  JSON bodies incl. hourly/regex cases), pagination loop, batch
  concurrency/error isolation, gate behaviour (write refused without
  env flags; dry-run makes no call).
- One manual live smoke (read-only): `doctor` + `list_sites` +
  a 1-URL `inspect_url` against `sc-domain:devstackio.com` using the
  owner's existing key. Live writes only on explicit owner say-so.

## Builder-check resolutions (2026-12-25)

Settled by the builder (correctable by the owner):

- Destructive `dry_run` also requires `GSC_ALLOW_DESTRUCTIVE=true`.
- `inspect_urls`: `max_urls` parameter, default 50, hard cap 200 per
  call; concurrency default 10. `query_search_analytics_all`:
  `max_rows` parameter default 100,000, page size 25,000, overall
  timeout, and a `truncated` flag in the result when caps stop it.
- `query_search_analytics` takes typed parameters (dates, dimensions,
  search type, structured filters) plus an optional raw
  `dimensionFilterGroups` pass-through for full API fidelity.
- `doctor`/`get_capabilities` are local-only (auth mode, env-flag
  states, version, tool count) — no network calls.
- Distribution is local `uv`/`uvx`-from-path only in v1; no PyPI.
- Retry/backoff counts and boolean env parsing (`1`/`true`) are
  builder's choice within the §5 bounded-retry rule.

Still open at install time (owner's choice, not built into the server):
README's OpenCode snippet — add-as-`gsc2`-alongside vs replace the
incumbent `gsc` entry.
