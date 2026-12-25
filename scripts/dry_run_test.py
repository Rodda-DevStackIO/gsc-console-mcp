"""End-to-end dry-run test of the MCP server over real stdio.

Spawns `uv run gsc-console-mcp` as a subprocess (real MCP client/server
handshake), then exercises the full gate matrix and read-only API calls:

  Config A (no env flags):  read-only tools + write refusal naming the gate
  Config B (WRITE=true):    dry_run preview, confirm refusal, destructive gate
  Config C (read-only):     list_sites, get_sitemap, analytics, inspect

All API calls are read-only; dry_run writes make zero HTTP by design and
no call ever executes a real write.

Usage:
    # PowerShell
    $env:GSC_CREDENTIALS_PATH = "C:\\path\\to\\service-account.json"
    uv run python scripts/dry_run_test.py

Optional:
    $env:GSC_SMOKE_SITE = "sc-domain:example.com"    # default: first property
    $env:GSC_SMOKE_URL  = "https://example.com/"     # homepage to inspect
"""

from __future__ import annotations

import asyncio
import json
import os
import sys

PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = os.environ.get("GSC_SMOKE_SITE")  # None → first property from list_sites
SMOKE_URL = os.environ.get("GSC_SMOKE_URL")

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""))


def env_for(**extra: str) -> dict[str, str]:
    env = dict(os.environ)
    if "GSC_CREDENTIALS_PATH" not in env:
        print("ERROR: set GSC_CREDENTIALS_PATH to your service-account key first.", file=sys.stderr)
        sys.exit(2)
    for k in ("GSC_ALLOW_WRITE", "GSC_ALLOW_DESTRUCTIVE"):
        env.pop(k, None)
    env.update({k: str(v) for k, v in extra.items()})
    return env


async def run_config(label: str, env_extra: dict, checks) -> None:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command="uv", args=["run", "gsc-console-mcp"], cwd=PROJ, env=env_for(**env_extra)
    )
    print(f"\n=== {label} ===")
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            await checks(session)


async def resolve_site(session) -> str:
    if SITE:
        return SITE
    res = await session.call_tool("list_sites", {})
    body = json.loads(res.content[0].text)
    urls = [s["siteUrl"] for s in body["data"].get("siteEntry", [])]
    if not urls:
        raise SystemExit("No properties visible to this service account.")
    return urls[0]


async def checks_a(session) -> None:
    tools = {t.name for t in (await session.list_tools()).tools}
    check("A0 handshake + 14 tools listed", len(tools) == 14, f"{len(tools)} tools")

    res = await session.call_tool("doctor", {})
    body = json.loads(res.content[0].text)
    check(
        "A1 doctor: local, no network, flags off",
        not res.is_error
        and body["auth_mode"] == "service_account"
        and body["allow_write"] is False
        and body["tool_count"] == 14,
        json.dumps(body),
    )

    site = await resolve_site(session)
    res = await session.call_tool("list_sites", {})
    body = json.loads(res.content[0].text)
    urls = [s["siteUrl"] for s in body["data"].get("siteEntry", [])]
    check("A2 list_sites (real API)", not res.is_error and site in urls, str(urls))

    res = await session.call_tool(
        "submit_sitemap", {"site_url": site, "feedpath": "https://example.com/sitemap.xml", "dry_run": True}
    )
    check(
        "A3 write refused without GSC_ALLOW_WRITE",
        res.is_error and "GSC_ALLOW_WRITE" in res.content[0].text,
        res.content[0].text[:120],
    )

    res = await session.call_tool("get_site", {"site_url": "not-a-url"})
    check(
        "A4 bad siteUrl → actionable isError",
        res.is_error and "sc-domain:" in res.content[0].text,
        res.content[0].text[:120],
    )


async def checks_b(session) -> None:
    site = await resolve_site(session)
    feedpath = f"{site.rstrip('/')}/sitemap.xml" if site.startswith("http") else "https://example.com/sitemap.xml"

    res = await session.call_tool(
        "submit_sitemap", {"site_url": site, "feedpath": feedpath, "dry_run": True}
    )
    body = json.loads(res.content[0].text) if not res.is_error else {}
    check(
        "B1 dry_run preview (zero HTTP by design)",
        not res.is_error
        and body.get("data", {}).get("method") == "PUT"
        and "sitemap.xml" in body.get("data", {}).get("url", ""),
        json.dumps(body.get("data", {}))[:160],
    )

    res = await session.call_tool("submit_sitemap", {"site_url": site, "feedpath": feedpath})
    check(
        "B2 real submit WITHOUT confirm → refused, ask-first text",
        res.is_error
        and "confirm" in res.content[0].text.lower()
        and "user" in res.content[0].text.lower(),
        res.content[0].text[:160],
    )

    res = await session.call_tool("add_site", {"site_url": site})
    check(
        "B3 add_site without confirm → refused",
        res.is_error and "confirm" in res.content[0].text.lower(),
        res.content[0].text[:120],
    )

    res = await session.call_tool(
        "delete_sitemap", {"site_url": site, "feedpath": feedpath, "dry_run": True}
    )
    check(
        "B4 delete needs GSC_ALLOW_DESTRUCTIVE even for dry_run",
        res.is_error and "GSC_ALLOW_DESTRUCTIVE" in res.content[0].text,
        res.content[0].text[:140],
    )

    res = await session.call_tool(
        "query_search_analytics",
        {"site_url": site, "start_date": "2026-12-01", "end_date": "2026-12-07", "dimensions": ["date"]},
    )
    check("B5 analytics query with env write-flag on (read path unaffected)", not res.is_error)


async def checks_c(session) -> None:
    site = await resolve_site(session)

    res = await session.call_tool("list_sitemaps", {"site_url": site})
    body = json.loads(res.content[0].text) if not res.is_error else {}
    sitemaps = body.get("data", {}).get("sitemap", [])
    if sitemaps:
        res = await session.call_tool("get_sitemap", {"site_url": site, "feedpath": sitemaps[0]["path"]})
        data = json.loads(res.content[0].text).get("data", {}) if not res.is_error else {}
        check(
            "C1 get_sitemap (real): sitemap details",
            not res.is_error and bool(data.get("path")),
            json.dumps(data)[:200],
        )
    else:
        print("SKIP  C1 get_sitemap — no sitemaps submitted for this property")

    res = await session.call_tool(
        "query_search_analytics_all",
        {"site_url": site, "start_date": "2026-12-18", "end_date": "2026-12-24", "dimensions": ["date"], "max_rows": 100},
    )
    body = json.loads(res.content[0].text) if not res.is_error else {}
    check(
        "C2 paginated analytics export (real)",
        not res.is_error and body.get("pages_fetched", 0) >= 1 and "truncated" in body,
        f"pages={body.get('pages_fetched')} rows={len(body.get('rows', []))} truncated={body.get('truncated')}",
    )

    if SMOKE_URL:
        res = await session.call_tool("inspect_url", {"site_url": site, "inspection_url": SMOKE_URL})
        body = json.loads(res.content[0].text) if not res.is_error else {}
        status = body.get("data", {}).get("indexStatusResult", {})
        check(
            "C3 inspect_url (real): verdict + coverage",
            not res.is_error and status.get("verdict") is not None,
            f"verdict={status.get('verdict')} coverage={status.get('coverageState')}",
        )
    else:
        print("SKIP  C3 inspect_url — set GSC_SMOKE_URL to run this check")

    res = await session.call_tool("get_capabilities", {})
    body = json.loads(res.content[0].text) if not res.is_error else {}
    check(
        "C4 get_capabilities: 10 endpoints listed",
        not res.is_error and len(body.get("endpoints", [])) == 10,
        str(body.get("endpoints")),
    )


async def main() -> int:
    await run_config("CONFIG A — no env flags (safe default)", {}, checks_a)
    await run_config("CONFIG B — GSC_ALLOW_WRITE=true (no destructive)", {"GSC_ALLOW_WRITE": "true"}, checks_b)
    await run_config("CONFIG C — read-only against real API", {}, checks_c)

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n===== DRY RUN SUMMARY: {passed}/{len(RESULTS)} checks passed =====")
    for name, ok, detail in RESULTS:
        if not ok:
            print(f"FAILED: {name} — {detail}")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
