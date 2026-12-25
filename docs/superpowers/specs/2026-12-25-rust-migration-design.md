# Rust migration for gsc-console-mcp

## Decision and scope

The owner chose a staged Rust replacement to reduce memory and startup
cost and distribute one executable. Keep `python-reference` at `c1670d3`
as the tested fallback. Develop on `rust-migration`. A permanent dual
implementation doubles maintenance; a separate repository splits the
release history and client documentation. Neither is part of this migration.

## Compatibility contract

Use the Python reference's registered schemas, tests and request builders
as the behavioral baseline. Keep `gsc-console-mcp`, stdio JSON-RPC, the
14 tool names, argument names, required fields, defaults, result keys,
annotations, structured and text results, progress, cancellation and
actionable tool errors. Compare semantic JSON, ignoring ordering, generated
schema titles, protocol request IDs, timing and runtime version strings.
Diagnostics must identify the actual implementation. No HTTP server, new
Google endpoints, persistent user data or browser OAuth.

Use Rust with rmcp, Tokio, reqwest and Serde. Separate tool registration,
input validation, service-account authentication, Google HTTP transport,
and the two multi-request helpers. Choose compatible crate versions and an
established service-account library during implementation; lock dependencies.
Use one reusable HTTP client and separately cached read/write tokens. Preserve
scope boundaries, one coordinated refresh after 401, bounded 429/5xx retries,
and shutdown cleanup. Keep stdout for protocol traffic only.

Keep `GSC_CREDENTIALS_PATH`, `GSC_ALLOW_WRITE`, `GSC_ALLOW_DESTRUCTIVE`,
`dry_run` and `confirm` behavior. Require human approval through a client
configured to prompt for each mutation. The server cannot verify a caller's
assertion of consent. Leave writes off by default; previews require the
same environment flags and send no requests. Never use real mutations for
verification. Use synthetic credentials and mock Google responses in CI.

Preserve the 25,000-row page limit, default 100,000-row and 120-second
export limits, 200-URL ceiling, default 50 URLs and maximum 10 concurrent
inspections per batch. Preserve partial results and per-URL errors where
the reference returns them. Stop queued work on cancellation.

## Evidence required for cutover

1. Exercise authentication, site listing, analytics and inspection first.
   Then complete all ten API methods, both helpers and both diagnostics.
2. Map each of the 117 Python test cases to Rust or cross-process contract
   coverage. Replace implementation-specific assertions with equivalent
   observable behavior and explain any deviation. Exercise the release binary
   over stdio with an independent client. Require zero unresolved contract
   failures and no real Google calls in automated tests.
3. Compare release Rust against Python on the same Windows host with the
   same client, synthetic payloads and logging. Report median startup over
   five launches, idle working set, CPU time, sampled peak memory and cleanup
   for three 200-URL batches, one 25k export, five 100k exports and 100 small
   calls. Include launcher descendants, exclude the client. Require lower
   median startup and idle memory, no increase in peak 100k memory, no
   remaining server processes. Earlier absolute performance targets are
   aspirations. If a gate fails, retain Python and report the evidence.
4. Once gates pass, make Rust the sole production implementation on the
   migration branch. Keep Python reference code on its own branch. Update
   README, client examples, contribution instructions, CI, dependency updates
   and release packaging. Cover the existing `master` branch in CI as well
   as `main` and migration pull requests. Target Windows, macOS and Linux x64 and arm64;
   distinguish locally tested binaries from CI-only targets. Keep service
   account files, local logs and audit data out of release artifacts.
5. Leave `master`, existing tags, remote publication and release creation
   untouched pending explicit integration instructions.
