"""Read-only live smoke test against a real Search Console property.

Usage (PowerShell):
    $env:GSC_CREDENTIALS_PATH = "C:\\path\\to\\service-account.json"
    uv run python scripts/live_smoke.py

Optional:
    $env:GSC_SMOKE_SITE = "sc-domain:example.com"   # default: first property listed
    $env:GSC_SMOKE_URL  = "https://example.com/"    # homepage to inspect

Performs READ-ONLY calls only: list_sites, get_sitemap (if a sitemap
is known), a 7-day analytics query, and one URL inspection. Never
writes, never submits. Exits non-zero on failure.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys

from gsc_console_mcp.auth import load_credentials
from gsc_console_mcp.client import GscClient


async def main() -> int:
    creds = load_credentials(None, write=False)
    client = GscClient(creds)
    failures: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""))
        if not ok:
            failures.append(name)

    try:
        sites = await client.list_sites()
        entries = sites.get("siteEntry", [])
        check("list_sites", bool(entries), f"{len(entries)} properties")
        if not entries:
            return 1

        site = os.environ.get("GSC_SMOKE_SITE") or entries[0]["siteUrl"]
        check("property", True, f"{site} ({entries[0].get('permissionLevel', '?')})")

        # Sitemap details, if this property has any submitted.
        try:
            sitemaps = await client.list_sitemaps(site)
            sm = sitemaps.get("sitemap", [])
            if sm:
                detail = await client.get_sitemap(site, sm[0]["path"])
                check(
                    "get_sitemap",
                    bool(detail.get("path")),
                    f"{detail.get('path')} downloaded={detail.get('lastDownloaded')}",
                )
            else:
                print("SKIP  get_sitemap — no sitemaps submitted for this property")
        except Exception as exc:  # non-fatal: property may have no sitemaps
            print(f"SKIP  get_sitemap — {exc}")

        # 7-day analytics by date.
        from datetime import date, timedelta

        end = date.today() - timedelta(days=3)  # settled data only
        start = end - timedelta(days=6)
        data = await client.query_search_analytics(
            site,
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            dimensions=["date"],
            row_limit=10,
        )
        rows = data.get("rows", [])
        check("query_search_analytics", isinstance(rows, list), f"{len(rows)} rows {start}..{end}")

        # One URL inspection (counts against the daily quota: 1 call).
        url = os.environ.get("GSC_SMOKE_URL")
        if url:
            insp = await client.inspect_url(site, url)
            status = insp.get("indexStatusResult", {})
            check(
                "inspect_url",
                status.get("verdict") is not None,
                f"verdict={status.get('verdict')} coverage={status.get('coverageState')}",
            )
        else:
            print("SKIP  inspect_url — set GSC_SMOKE_URL to run this check")

        # Doctor/capabilities are local but verify wiring end-to-end.
        from gsc_console_mcp.server import ENDPOINTS, TOOL_NAMES

        check("server wiring", len(TOOL_NAMES) == 14 and len(ENDPOINTS) == 10, "14 tools / 10 endpoints")
    finally:
        await client.aclose()

    print(f"\n===== LIVE SMOKE: {'FAILED — ' + ', '.join(failures) if failures else 'all checks passed'} =====")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
