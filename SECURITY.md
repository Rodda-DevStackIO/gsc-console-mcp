# Security Policy

## Scope

`gsc-console-mcp` handles one sensitive artifact: your Google Cloud
**service-account private key** (path given by `GSC_CREDENTIALS_PATH`).
The server itself performs no writes unless two independent gates are
open (operator env switch + per-action `confirm=true`), never logs
credentials, and writes nothing to stdout except MCP JSON-RPC.

## Reporting a vulnerability

Please **do not** open a public issue for security problems.

- Preferred: GitHub **Security Advisories** → "Report a vulnerability"
  on this repository (private reporting to the maintainer).
- Alternative: email the maintainer via the address on their GitHub
  profile.

Include: what you found, reproduction steps, and impact. We aim to
respond within 7 days and to publish a fix or mitigation within 30 days
for confirmed issues.

## Credential handling guarantees

- The key file is read once, at client construction; its contents are
  never logged, returned by any tool, or written to disk by the server.
- Tokens are minted in-memory with the minimum scope for the call
  (readonly for reads, full webmasters scope for gated writes).
- `.gitignore` excludes common key-file name patterns; never commit a
  key. If one leaks, delete the key in Google Cloud Console immediately
  and create a new one — deleting a GSC user is not enough.

## What this server deliberately does not do

- No Indexing-API "ping" (Google restricts it to JobPosting/Video).
- No hosted/HTTP mode in v1 — stdio only, so the key never travels a
  network socket beyond Google's own endpoints.
- No telemetry, no analytics, no third-party calls.
