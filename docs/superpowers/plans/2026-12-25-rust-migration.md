# Rust migration implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Ship one Rust executable compatible with the tested Python server.

**Architecture:** Keep the Cargo project at the repository root alongside Python until cutover. Route typed MCP handlers through a shared application service, inject authentication and HTTP at the boundary, and use the same production handlers in offline tests.

**Tech stack:** Rust, rmcp, Tokio, reqwest, Serde, a scoped service-account library, Python MCP client for independent verification.

**Spec:** [Approved design](../specs/2026-12-25-rust-migration-design.md)

## Global constraints

Work on `rust-migration`. Preserve `python-reference` at `c1670d3`, `master`, and tags. No publishing, real mutations, private fixtures, or live CI requests. Preserve all 14 tools, original environment variables, stdio, and JSON contracts. Keep local credentials and benchmark logs outside tracked files. Run focused tests red before each implementation, then green and the full suite before each local commit.

## Review focus

1. Invalid inputs must fail before HTTP (tasks 2–4).
2. Concurrent 401s must share refresh; cancelled waiters must stop (task 2).
3. A timeout during progress must preserve only completed pages (task 3).
4. Previews and refusals must produce zero network calls (task 4).
5. Large outputs must stay equivalent in text and structured results, with no children left on exit (task 5).

### Task 1: Capture the contract and start the stdio server

- [ ] Export `uv run --locked pytest --collect-only -q -o addopts=` node IDs to `tests/contract/cases.json`. Record Python schemas and annotations using synthetic fixtures in `tests/contract/tools.json`. Include 10 analytics, 17 auth, 5 batch limits, 17 client, 9 inspection, 16 pagination, 34 server and 9 transport cases.
- [ ] Add `scripts/check_contract.py` with an executable argument and tests for initialization, clean stdout, discovery, `doctor`, `get_capabilities` and EOF shutdown. Verify it passes against Python and fails without the Rust binary.
- [ ] Create `Cargo.toml`, `Cargo.lock`, `src/main.rs`, `src/lib.rs`, `src/server.rs`; ignore `/target/`. Implement `Server::new` with injected dependencies, stdio and local tools. Keep unsupported handlers unadvertised until implemented. Run `cargo build --locked` and the diagnostic checks. Commit the harness and bootstrap.

### Task 2: Establish scoped transport and site listing

- [ ] In `tests/transport.rs` use scripted replies to test `list_sites`, missing/unreadable keys, scope selection, simultaneous refresh, cancellation, 401 replay, bounded 429/5xx retries, redirects and malformed responses. Run `cargo test --test transport` to reproduce missing behavior.
- [ ] Implement `src/auth.rs` and `src/client.rs`. Accept only explicit service-account JSON from `GSC_CREDENTIALS_PATH`. Verify scoped OAuth access tokens are supported before selecting the library. Never fall back to ambient credentials. Keep independent read/write caches, one refresh after 401 and three transient retries. Return user-facing errors without token material.
- [ ] Connect `list_sites` to `Client::execute` with typed request and response envelopes. Test against the offline adapter, run `cargo test --locked`, commit.

### Task 3: Port analytics and inspection

- [ ] Write failing tests in `tests/analytics.rs` and `tests/inspection.rs` covering the 40 analytics, pagination, inspection and batch cases. Include invalid calendar dates, limit clamping, mixed URLs, malformed ports, cancellation during progress and an in-flight counter that never exceeds 10.
- [ ] Implement `src/validation.rs`, `src/analytics.rs`, `src/inspection.rs`. Match filter conversion and inspection result unwrapping. Preserve 25,000 rows/page, 100,000 default rows, 120 seconds, zero-timeout first page, 50 default URLs and 200 maximum. Propagate cancellation and progress through both helpers.
- [ ] Register the four tools in `src/server.rs`; run `cargo test --locked` and check response equivalence for all seven implemented tools. Commit.

### Task 4: Complete site and sitemap operations

- [ ] Test encoded site and feed path segments and optional `sitemapIndex` in `tests/sites_sitemaps.rs`. For each mutation cover disabled flags, required destructive flag, invalid input, dry run, missing confirmation and confirmed mock request.
- [ ] Implement `src/sites.rs` and `src/sitemaps.rs` using the same request description for previews and dispatch. Require write flags before validation, confirmation after validation for actual writes. Document that client prompts enforce human approval.
- [ ] Finish the 14-tool contract comparison. Map all 117 IDs to named tests with equivalent observable assertions. Reject missing or duplicate mappings and explain implementation-specific substitutions. Run `cargo test --locked`, `uv run --locked pytest -W error` and the full independent protocol check. Commit.

### Task 5: Measure and decide (IN PROGRESS)

- [ ] Build `cargo build --release --locked`. Create a test-only fixture runner and `scripts/benchmark.py` using identical synthetic responses for both implementations. Keep mock injection out of production CLI flags.
- [ ] Run five launches per implementation without competing builds. Measure process trees excluding the client. Check 3 × 200 URLs, 25,000 rows, 5 × 100,000 rows and 100 small reads. Verify all counts, final row keys, text/structured equality, CPU, sampled peak, retained memory and process exit.
- [ ] Record results in `docs/benchmarks.md`. Require lower median startup and idle RAM, no higher peak on 100k, zero remaining processes and zero unresolved contract failures. If any gate fails, keep Python primary and report the failed gate. Commit evidence.

### Task 6: Cut over only after passing

- [ ] Replace runtime Python packaging and implementation on `rust-migration` with Rust. Keep independent developer-only checks runnable with declared test dependencies. Retain the reference on its branch. Update README, client examples, CHANGELOG, CONTRIBUTING, SECURITY, CODEOWNERS and `.github` automation for Cargo, Rust checks and release binaries.
- [ ] Configure x64/arm64 for Windows, Linux and macOS, unique archive names and checksums. Validate workflows locally; record unexecuted CI targets explicitly.
- [ ] Run `cargo fmt --check`, `cargo clippy --locked --all-targets -- -D warnings`, `cargo test --locked`, release build and packaged stdio smoke checks. Check tracked files and `git diff --check`. Commit locally and report rollback instructions. Leave integration and publishing to the owner.
