# Changelog

All notable changes to this project are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/); the
project uses [Semantic Versioning](https://semver.org/).

## [0.1.1] — 2026-12-25

- Target Linux and macOS on x64 and ARM64, plus Windows x64. Publish SHA256SUMS for the available binaries. Linux ARM64 builds on a native runner.
- Add a local packaging rehearsal, quick start, SEO examples and API coverage table.
- Add weekly Cargo updates, a setup issue template and draft MCP Registry metadata.

## [0.1.0] — 2026-12-25

Initial Rust tag. The multi-platform release build failed.

### Added

- **14 tools** mapping 1:1 onto Google Search Console's 10 public API
  methods (`sites.*`, `sitemaps.*`, `searchanalytics.query`,
  `urlInspection.index:inspect`) plus two labelled helpers
  (`query_search_analytics_all` auto-pagination, `inspect_urls` bounded
  batch) and two local tools (`get_capabilities`, `doctor`).
- **Two-gate write permission model**: operator env switches
  (`GSC_ALLOW_WRITE`, `GSC_ALLOW_DESTRUCTIVE`, default off) plus
  per-action user approval (`confirm=true`, ask-first protocol);
  `dry_run=true` previews with zero HTTP and needs no approval.
- **MCP support**: ToolAnnotations, `outputSchema`
  + `structuredContent` on every tool, tool-execution errors as
  `isError:true` results with actionable text, stdio purity, progress
  notifications and cancellation for long-running tools.
- **Service-account auth only** (no OAuth flow in v1); readonly scope
  for reads, full scope for gated writes.
- Search Analytics: search types, `hour`/`searchAppearance`
  dimensions, `dataState`, regex filter operators, 25,000-row
  pagination, `aggregationType`.
- 401 token-expiry recovery (forced refresh + single retry), bounded
  retries on 429/5xx, quota-honest error messages (2,000
  inspections/day).
- 67 tests (no network, no credentials): mocked-transport client
  tests, pagination/cancellation seams, and in-memory JSON-RPC round
  trips verifying gates, `isError` semantics, annotations and schemas.
- CI (GitHub Actions): `cargo test --locked`, `cargo clippy --locked
  --all-targets -- -D warnings`, `cargo fmt --check` on Ubuntu + Windows.
- `scripts/live_smoke.py`: strictly read-only live verification (Python
  reference retained on `python-reference` branch).
- Docs: README with per-client setup (Claude Desktop/Code, Cursor,
  Codex CLI, OpenCode, Windsurf/VS Code), SECURITY.md, CONTRIBUTING.md,
  design spec and implementation plan under `docs/superpowers/`.
- Community files: CODE_OF_CONDUCT.md (Contributor Covenant 2.1),
  CODEOWNERS, issue templates (bug report / feature request forms),
  pull request template, .editorconfig.
- Automation: weekly GitHub Actions updates and a tag-triggered release workflow.

[0.1.1]: https://github.com/Rodda-DevStackIO/gsc-console-mcp/releases/tag/v0.1.1
[0.1.0]: https://github.com/Rodda-DevStackIO/gsc-console-mcp/tree/v0.1.0
