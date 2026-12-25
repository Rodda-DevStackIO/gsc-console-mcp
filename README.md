# gsc-console-mcp

[![CI](https://github.com/Rodda-DevStackIO/gsc-console-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/Rodda-DevStackIO/gsc-console-mcp/actions/workflows/ci.yml)
[![Rust](https://img.shields.io/badge/rust-1.99+-blue)](Cargo.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![MCP](https://img.shields.io/badge/MCP-stdio-green)](https://modelcontextprotocol.io)

**Our own Google Search Console MCP server**, modelled 1:1 on the 10
methods Google actually exposes — no invented reports, no opinions
buried in tool names. Works with Claude Desktop / Claude Code, Cursor,
Codex CLI, OpenCode, Windsurf, VS Code and any other MCP client over
stdio. Service-account auth (no browser OAuth dance), and a **two-gate
permission model**. Writes are disabled by default. Enable them only
with a client configured to request human approval for each write.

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
- **MCP-spec compliant** (protocol 2025-11-25): ToolAnnotations on
  every tool, `outputSchema` + `structuredContent`, tool-execution
  errors as `isError:true` results with actionable text, stdio purity,
  progress notifications and cancellation for long-running tools.
- **Lightweight and fast.** Built in Rust with [`rmcp`](https://crates.io/crates/rmcp),
  [`reqwest`](https://crates.io/crates/reqwest) and [`yup-oauth2`](https://crates.io/crates/yup-oauth2).
  No Python interpreter, no `uv`, no heavyweight Google SDK. Standalone
  executable — download and run. 67 tests that need no network and no
  credentials.
- **Measured advantage over the Python prototype:** 77.5% faster cold
  startup (0.53s vs 2.37s) and 76% less idle memory (19 MB vs 80 MB).

## Install

Download the latest binary from
[GitHub Releases](https://github.com/Rodda-DevStackIO/gsc-console-mcp/releases):

| Platform | Asset |
|---|---|
| Linux x64 | `gsc-console-mcp-linux-x64` |
| Linux ARM64 | `gsc-console-mcp-linux-arm64` |
| Windows x64 | `gsc-console-mcp-windows-x64.exe` |
| macOS x64 | `gsc-console-mcp-macos-x64` |
| macOS ARM64 | `gsc-console-mcp-macos-arm64` |

Download `SHA256SUMS` from the same release and compare the checksum for
your file. On Linux use `sha256sum FILE`, on macOS `shasum -a 256 FILE`,
or in PowerShell `Get-FileHash FILE -Algorithm SHA256`. Replace `FILE` with
the downloaded filename. On Linux and macOS, run `chmod +x FILE` before
configuring the MCP client.

Or build from source:

```bash
git clone https://github.com/Rodda-DevStackIO/gsc-console-mcp.git
cd gsc-console-mcp
cargo build --release --locked
# binary: target/release/gsc-console-mcp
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

- server binary: `/path/to/gsc-console-mcp` (or `.exe` on Windows)
- key file: `/path/to/service-account.json`

#### Claude Desktop / Claude Code (`claude_desktop_config.json` or `claude mcp add`)

```json
{
  "mcpServers": {
    "gsc": {
      "command": "/path/to/gsc-console-mcp",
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
  -- /path/to/gsc-console-mcp
```

#### Cursor (`~/.cursor/mcp.json` or project `.cursor/mcp.json`)

```json
{
  "mcpServers": {
    "gsc": {
      "command": "/path/to/gsc-console-mcp",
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
command = "/path/to/gsc-console-mcp"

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
        "command": ["/path/to/gsc-console-mcp"],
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

Same shape as Claude Desktop: `command` + `env`.

Windows note: use forward slashes or escaped backslashes in JSON
paths; the binary must be on `PATH` or referenced by full path
(check with `where gsc-console-mcp` / `which gsc-console-mcp`).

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
- **`confirm=true`** is the caller's assertion that you approved the action.
  The server requires it for each write but cannot verify human consent.
  Require per-call approval in your MCP client. If your client cannot
  enforce that, leave writes disabled.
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
cargo fmt --check        # formatting
cargo clippy --locked --all-targets -- -D warnings  # lints
cargo test --locked      # 67 tests — no network, no credentials needed
cargo build --release --locked  # standalone binary
```

Tests use `reqwest` mock transports and in-memory MCP client/server
streams, including full JSON-RPC round trips that verify
`isError` semantics, write gates, URL encoding, pagination and batch
concurrency.

Layout:

```
src/
  auth.rs          service-account loading + write gates + confirm gate
  client.rs        reqwest REST client — one method per API endpoint
  server.rs        MCP server wiring; all 14 tool handlers
  analytics.rs     searchanalytics.query + pagination helper
  inspection.rs    urlInspection + bounded batch helper
  validation.rs    shared input checks (site URLs, dates, feedpaths)
  schemas.rs       MCP tool input/output JSON schemas
  lib.rs           crate root; Progress trait
  main.rs          stdio entrypoint
tests/
  transport.rs     auth, refresh, retries, cancellation
  analytics.rs     pagination, cancellation, partial results
  inspection.rs    bounds, malformed URLs, batch concurrency
  sites_sitemaps.rs write gates, dry-run previews, encoding
  bait.rs          adversarial inputs (24 tests)
```

Design spec and implementation plan live in `docs/superpowers/`.

## Security

- The server never writes to stdout except JSON-RPC; logs go to stderr.
- Credentials are read once at client construction and never logged.
- Report vulnerabilities via GitHub security advisories or open an
  issue — see [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE) © 2026 [Rodda Vinod Kumar](https://www.devstackio.com)
