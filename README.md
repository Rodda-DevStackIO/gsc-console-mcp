# gsc-console-mcp

[![CI](https://github.com/Rodda-DevStackIO/gsc-console-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/Rodda-DevStackIO/gsc-console-mcp/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![MCP](https://img.shields.io/badge/MCP-stdio-green)](https://modelcontextprotocol.io)

**Our own Google Search Console MCP server**, modelled 1:1 on the 10
methods Google actually exposes — no invented reports, no opinions
buried in tool names. Works with Claude Desktop / Claude Code, Cursor,
Codex CLI, OpenCode, Windsurf, VS Code and any other MCP client over
stdio. Service-account auth (no browser OAuth dance), and a **two-gate
permission model** so an AI agent can never write to your Search
Console without your explicit per-action approval.

> Not affiliated with Google. "Google Search Console" is a trademark of Google LLC.

## Why this server?

- **Endpoint fidelity.** One tool per Google API method
  (`sites.*`, `sitemaps.*`, `searchanalytics.query`,
  `urlInspection.index:inspect`) with full parameter pass-through: all
  search types, the `hour` dimension, `dataState`, regex filters,
  25,000-row pagination. Auditable against
  [Google's API docs](https://developers.google.com/webmaster-tools).
- **Honest limits.** No Crawl Stats / Links / Core Web Vitals /
  Page-Indexing aggregates — **Google does not expose those via its
  public API**, so no MCP server can. This server says so instead of
  faking it. No Indexing-API "ping": Google restricts that API to
  JobPosting/Video content.
- **Two-gate writes (human in the loop).** Env switches are the
  operator's capability flag; every real write *also* requires
  `confirm=true`, which the agent may only pass **after asking you**.
  See [Permission model](#permission-model).
- **MCP-spec compliant** (protocol 2026-07-28): ToolAnnotations on
  every tool, `outputSchema` + `structuredContent`, tool-execution
  errors as `isError:true` results with actionable text, stdio purity,
  progress notifications and cancellation for long-running tools.
- **Boring and testable.** Pure `httpx` REST client, no heavyweight
  Google SDK, 71 tests that need no network and no credentials.

## Install

Requires [Python 3.11+](https://www.python.org) and
[`uv`](https://docs.astral.sh/uv/) (recommended) or pip.

```bash
git clone https://github.com/Rodda-DevStackIO/gsc-console-mcp.git
cd gsc-console-mcp
uv sync                 # or: pip install -e .
```

### 1. Create a service account

1. [Google Cloud Console](https://console.cloud.google.com) → create
   (or pick) a project → enable the **Google Search Console API**.
2. IAM & Admin → Service accounts → **Create service account** →
   Keys → **Add key → JSON**. Keep the file somewhere private
   (e.g. `~/.config/gsc/my-key.json`).
3. Search Console → your property → **Settings → Users and permissions
   → Add user** → paste the service-account email
   (`name@project.iam.gserviceaccount.com`).
   - **Owner** if you want write tools; **Reader** for read-only use.

No browser sign-in is ever needed — the key authenticates directly.

### 2. Register it with your MCP client

All examples assume:

- server directory: `/path/to/gsc-console-mcp`
- key file: `/path/to/service-account.json`

#### Claude Desktop / Claude Code (`claude_desktop_config.json` or `claude mcp add`)

```json
{
  "mcpServers": {
    "gsc": {
      "command": "uv",
      "args": ["--directory", "/path/to/gsc-console-mcp", "run", "gsc-console-mcp"],
      "env": {
        "GSC_CREDENTIALS_PATH": "/path/to/service-account.json",
        "GSC_ALLOW_WRITE": "false",
        "GSC_ALLOW_DESTRUCTIVE": "false"
      }
    }
  }
}
```

Claude Code one-liner:

```bash
claude mcp add gsc -e GSC_CREDENTIALS_PATH=/path/to/service-account.json \
  -e GSC_ALLOW_WRITE=false -e GSC_ALLOW_DESTRUCTIVE=false \
  -- uv --directory /path/to/gsc-console-mcp run gsc-console-mcp
```

#### Cursor (`~/.cursor/mcp.json` or project `.cursor/mcp.json`)

```json
{
  "mcpServers": {
    "gsc": {
      "command": "uv",
      "args": ["--directory", "/path/to/gsc-console-mcp", "run", "gsc-console-mcp"],
      "env": {
        "GSC_CREDENTIALS_PATH": "/path/to/service-account.json",
        "GSC_ALLOW_WRITE": "false",
        "GSC_ALLOW_DESTRUCTIVE": "false"
      }
    }
  }
}
```

#### Codex CLI (`~/.codex/config.toml`)

```toml
[mcp_servers.gsc]
command = "uv"
args = ["--directory", "/path/to/gsc-console-mcp", "run", "gsc-console-mcp"]

[mcp_servers.gsc.env]
GSC_CREDENTIALS_PATH = "/path/to/service-account.json"
GSC_ALLOW_WRITE = "false"
GSC_ALLOW_DESTRUCTIVE = "false"
```

#### OpenCode (`opencode.jsonc`)

```jsonc
{
  "mcp": {
    "servers": {
      "gsc": {
        "type": "local",
        "command": ["uv", "--directory", "/path/to/gsc-console-mcp", "run", "gsc-console-mcp"],
        "environment": {
          "GSC_CREDENTIALS_PATH": "/path/to/service-account.json",
          "GSC_ALLOW_WRITE": "false",
          "GSC_ALLOW_DESTRUCTIVE": "false"
        }
      }
    }
  }
}
```

#### Windsurf / VS Code / any `mcpServers`-style client

Same shape as Claude Desktop: `command` + `args` + `env`.

Windows note: use forward slashes or escaped backslashes in JSON
paths; `uv` must be on `PATH` (check with `where uv` / `which uv`).

## Tools (14)

| Tool | Google method | Notes |
|---|---|---|
| `list_sites` | `sites.list` | properties + permission levels |
| `get_site` | `sites.get` | verification/ownership details |
| `add_site` | `sites.add` | ✍ write, gated |
| `delete_site` | `sites.delete` | ✍✍ destructive, gated |
| `list_sitemaps` | `sitemaps.list` | status, errors, URL counts |
| `get_sitemap` | `sitemaps.get` | last submitted/downloaded, indexed counts |
| `submit_sitemap` | `sitemaps.submit` | ✍ write, gated |
| `delete_sitemap` | `sitemaps.delete` | ✍✍ destructive, gated |
| `query_search_analytics` | `searchanalytics.query` | all dims/types/filters, 1 page ≤ 25k rows |
| `query_search_analytics_all` | same, auto-paginated | helper; `truncated` flag when capped |
| `inspect_url` | `urlInspection.index:inspect` | verdict, coverage, canonicals, rich results |
| `inspect_urls` | same, bounded batch | ≤ 200 URLs/call, 10 concurrent |
| `get_capabilities` | local | tool list + endpoints + gate states |
| `doctor` | local | setup check; makes no API calls |

### Quotas to respect

- **URL Inspection:** 2,000 calls/day per property (600/min).
  `inspect_urls` caps concurrency and batch size; chunk big lists.
- **Analytics:** 25,000 rows per request; `query_search_analytics_all`
  paginates with a `max_rows` guard and reports `truncated` when a cap
  stopped it early.

## Permission model

Writes are gated **twice**, so the human is always in the loop:

```
AI agent calls submit_sitemap(...)
        │
        ▼
Gate 1 — operator env switch (you, per session)
        GSC_ALLOW_WRITE=true?   (deletes: + GSC_ALLOW_DESTRUCTIVE=true)
        │ no → refused, names the env var. Zero HTTP.
        ▼ yes
Gate 2 — user approval (you, per action)
        Agent must ASK you first and may preview with dry_run=true.
        Only after you say yes may it re-call with confirm=true.
        │ confirm missing → refused:
        │ "Ask the user for explicit permission first, then call
        │  again with confirm=true only after they approve."
        ▼
      executes
```

- **Env flags** (`GSC_ALLOW_WRITE`, `GSC_ALLOW_DESTRUCTIVE`) are the
  operator's capability switch for the session — default **off**.
- **`confirm=true`** records *your* approval of that one action. The
  server cannot verify you were actually asked, but it makes acting on
  the agent's own initiative structurally impossible: without
  `confirm` the call is refused before any HTTP happens, and the
  refusal text instructs the model to ask the user.
- **`dry_run=true`** needs no approval — it returns the exact HTTP
  request with zero network calls. It is the preview you see *before*
  being asked.
- Reads and local tools are never gated.

## Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `GSC_CREDENTIALS_PATH` | — (required) | path to the service-account JSON key |
| `GSC_ALLOW_WRITE` | `false` | operator switch: enables `add_site`, `submit_sitemap` |
| `GSC_ALLOW_DESTRUCTIVE` | `false` | operator switch: additionally enables `delete_site`, `delete_sitemap` (dry-run included) |

Values `1`/`true` (case-insensitive) count as enabled.

## Development

```bash
uv sync                 # install deps + dev group
uv run pytest           # 71 tests — no network, no credentials needed
```

Tests use `httpx.MockTransport` and in-memory MCP client/server
streams, including full JSON-RPC round trips that verify
`isError` semantics, write gates, URL encoding, pagination and batch
concurrency. Two optional live scripts (need a real key; both are
read-only — the dry-run one never executes a real write):

```powershell
$env:GSC_CREDENTIALS_PATH = "C:\path\to\key.json"
uv run python scripts/live_smoke.py      # quick read-only API checks
uv run python scripts/dry_run_test.py    # full stdio handshake + gate matrix
```

Layout:

```
src/gsc_console_mcp/
  auth.py             service-account loading + write gates + confirm gate
  client.py           httpx REST client — one method per API endpoint
  mcp_errors.py       tool-boundary error conversion (isError semantics)
  tools_sites.py      sites.list/get/add/delete
  tools_sitemaps.py   sitemaps.list/get/submit/delete
  tools_analytics.py  searchanalytics.query + pagination helper
  tools_inspection.py urlInspection + bounded batch helper
  tools_registry.py   analytics/inspection/local tool registration
  server.py           MCPServer wiring; create_server() / main()
```

Design spec and implementation plan live in `docs/superpowers/`.

## Security

- The server never writes to stdout except JSON-RPC; logs go to stderr.
- Credentials are read once at client construction and never logged.
- Report vulnerabilities via GitHub security advisories or open an
  issue — see [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE) © 2026 [Rodda Vinod Kumar](https://www.devstackio.com)
