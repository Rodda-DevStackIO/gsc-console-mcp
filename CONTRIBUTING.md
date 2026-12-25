# Contributing

Thanks for your interest! This is a small, opinionated server:
**endpoint fidelity and human-in-the-loop safety first**, features
second. Read the design spec before proposing changes:
`docs/superpowers/specs/2026-12-25-gsc-console-mcp-design.md`.

## Ground rules

1. **One tool = one Google API method.** New tools must map to a real
   endpoint in the [Search Console API](https://developers.google.com/webmaster-tools)
   with full parameter pass-through. No invented reports — if Google's
   API doesn't expose it (Crawl Stats, Links, Core Web Vitals), we say
   so in the README instead of faking it.
2. **Writes stay two-gated.** Never weaken `auth.require_write`,
   `auth.require_confirm`, or the dry-run-exempt-but-gated ordering.
   Any change to the permission model needs an issue discussion first.
3. **Spec compliance.** Tool annotations, `outputSchema` on every
   tool, `isError:true` results with actionable text for expected
   failures, nothing on stdout except JSON-RPC.

## Dev setup

```bash
git clone https://github.com/Rodda-DevStackIO/gsc-console-mcp.git
cd gsc-console-mcp
cargo test --locked      # 67 tests — no network, no credentials
cargo clippy --locked --all-targets -- -D warnings
cargo fmt --check
```

## Workflow

- Branch from `main`; one logical change per PR.
- **TDD**: every behavior change starts with a failing test. The suite
  uses `reqwest` mock transports and in-memory MCP streams — keep it
  that way; CI has no Google credentials.
- Live verification (optional, needs a real service-account key):
  use `scripts/live_smoke.py` (Python, strictly read-only) with the
  Python reference on the `python-reference` branch.
- Update `CHANGELOG.md` and the README tool table when tool surface
  changes.
- Commit messages: `feat:` / `fix:` / `docs:` / `test:` prefixes.

## What makes a good PR here

- Tests that pin the *contract* (request shape, gate ordering, error
  text), not implementation details.
- Error messages a model can act on: name the bad input, the expected
  form, or the env var / approval step that unblocks it.
- No new dependencies without justification — the current set
  (`rmcp`, `reqwest`, `serde`, `tokio`, `yup-oauth2`) is deliberately
  small.

## License

By contributing you agree your contributions are licensed under the
project's [MIT License](LICENSE).

## Rehearse a release locally

Put the five unarchived binaries under their README asset names in
`target/rehearsal/`. With Python 3, PyYAML, Bash, `file` and GNU `sha256sum`
available, run `python tests/release_sandbox.py target/rehearsal` from the
repository root. On Windows, set `BASH_EXE` to the Git Bash executable.
Use a trusted checkout: this runs the workflow's packaging and validation
shell commands in a temporary directory. It checks missing, empty and
mislabelled binaries and compares the checksums against the inputs.
It simulates GitHub responses for fresh, complete, partial and conflicting
releases. It does not run GitHub Actions, build the inputs or publish a release.

When rerunning a release, the workflow compares all previously uploaded
files against the local SHA-256 digests, including `SHA256SUMS`. Matching
files are preserved and only missing files are uploaded. If a digest is
missing or differs, investigate before publishing a new version. Prefer
rerunning failed jobs to keep the original build artifacts.

## MCP Registry preparation

`server.json` is a draft for the [official registry](https://github.com/modelcontextprotocol/registry).
GitHub releases distribute native binaries independently. Keep both manifest
versions in sync with `Cargo.toml` and retain the visible `mcp-name` marker
in the README. Check `cargo package --locked` and validate `server.json`
against its `$schema`. Registry submission requires a separately approved
crates.io publication, the rendered README marker, and authorization for
the GitHub organization namespace. The release workflow does neither publication.
