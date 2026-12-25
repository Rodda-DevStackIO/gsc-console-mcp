"""Live verification of all 14 MCP tools against real Google Search Console API.

Uses the operator's service-account credentials. Read-only tools make real API
calls; write tools use dry_run=true (no modifications). Reports which of the
10 Google API endpoints are exercised and whether any are missed.

Run:
    $env:GSC_CREDENTIALS_PATH = "C:\\Users\\Vinod\\.config\\gsc\\devstackio-seo-analytics-a7471239d860.json"
    uv run python tests/live_verify.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

creds_path = os.environ.get("GSC_CREDENTIALS_PATH", "")
if not creds_path:
    print("ERROR: GSC_CREDENTIALS_PATH environment variable not set")
    print('Set it like: $env:GSC_CREDENTIALS_PATH = "C:\\Users\\Vinod\\.config\\gsc\\devstackio-seo-analytics-a7471239d860.json"')
    sys.exit(1)
CREDENTIALS = Path(creds_path)
if not CREDENTIALS.exists():
    print(f"ERROR: Credentials file not found: {CREDENTIALS}")
    sys.exit(1)

SERVER = Path("target/release/gsc-console-mcp.exe").resolve()
if not SERVER.exists():
    print(f"ERROR: Rust binary not found: {SERVER}")
    print("Build with: cargo build --release --locked")
    sys.exit(1)

PROJ = Path(".").resolve()
RESULTS: list[dict] = []

# The 10 Google Search Console API endpoints and which MCP tools cover them
EXPECTED_ENDPOINTS = {
    "sites.list": "list_sites",
    "sites.get": "get_site",
    "sites.add": "add_site",
    "sites.delete": "delete_site",
    "sitemaps.list": "list_sitemaps",
    "sitemaps.get": "get_sitemap",
    "sitemaps.submit": "submit_sitemap",
    "sitemaps.delete": "delete_sitemap",
    "searchanalytics.query": "query_search_analytics",
    "urlInspection.index.inspect": "inspect_url",
}

TOOLS = [
    ("list_sites", {}),
    ("get_site", {"site_url": None}),  # filled after list_sites
    ("add_site", {"site_url": None, "dry_run": True}),
    ("delete_site", {"site_url": None, "dry_run": True}),
    ("list_sitemaps", {"site_url": None}),
    ("get_sitemap", {"site_url": None, "feedpath": None}),
    ("submit_sitemap", {"site_url": None, "feedpath": None, "dry_run": True}),
    ("delete_sitemap", {"site_url": None, "feedpath": None, "dry_run": True}),
    ("query_search_analytics", {"site_url": None, "start_date": "2026-11-25", "end_date": "2026-12-24", "dimensions": ["date"]}),
    ("query_search_analytics_all", {"site_url": None, "start_date": "2026-11-25", "end_date": "2026-12-24", "max_rows": 100}),
    ("inspect_url", {"site_url": None, "inspection_url": None}),
    ("inspect_urls", {"site_url": None, "urls": []}),
    ("get_capabilities", {}),
    ("doctor", {}),
]


class McpClient:
    def __init__(self, proc):
        self.proc = proc
        self.stdin = proc.stdin
        self.stdout = proc.stdout
        self._next_id = 1

    async def _send(self, msg: dict):
        self.stdin.write((json.dumps(msg) + "\n").encode())
        await self.stdin.drain()

    async def _read(self) -> dict:
        line = await asyncio.wait_for(self.stdout.readline(), timeout=60)
        if not line:
            raise RuntimeError("Server closed stdout")
        return json.loads(line)

    async def initialize(self) -> dict:
        await self._send({
            "jsonrpc": "2.0", "id": self._next_id,
            "method": "initialize",
            "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "live-verify", "version": "1"}},
        })
        self._next_id += 1
        resp = await self._read()
        await self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return resp

    async def list_tools(self) -> list:
        await self._send({"jsonrpc": "2.0", "id": self._next_id, "method": "tools/list"})
        self._next_id += 1
        resp = await self._read()
        return resp.get("result", {}).get("tools", [])

    async def call_tool(self, name: str, args: dict, call_id: int | None = None) -> dict:
        cid = call_id if call_id is not None else self._next_id
        if call_id is None:
            self._next_id += 1
        await self._send({
            "jsonrpc": "2.0", "id": cid,
            "method": "tools/call",
            "params": {"name": name, "arguments": args},
        })
        resp = await self._read()
        while resp.get("id") != cid:
            # skip notifications
            resp = await self._read()
        return resp.get("result", {})


async def main():
    env = dict(os.environ)
    env["GSC_ALLOW_WRITE"] = "false"
    env["GSC_ALLOW_DESTRUCTIVE"] = "false"

    proc = await asyncio.create_subprocess_exec(
        str(SERVER),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
        cwd=str(PROJ),
    )

    client = McpClient(proc)
    try:
        init = await client.initialize()
        print(f"Initialized: {init.get('result', {}).get('serverInfo', {})}")
        tools = await client.list_tools()
        tool_names = {t["name"] for t in tools}
        print(f"Discovered {len(tools)} tools: {sorted(tool_names)}")
        print()

        # Verify all 14 expected tools are present
        expected_tool_names = {n for n, _ in TOOLS}
        missing_tools = expected_tool_names - tool_names
        extra_tools = tool_names - expected_tool_names
        if missing_tools:
            print(f"MISSING TOOLS: {missing_tools}")
        if extra_tools:
            print(f"EXTRA TOOLS: {extra_tools}")
        print()

        # Discover a real property from list_sites
        site_url = None
        result = await client.call_tool("list_sites", {}, 100)
        RESULTS.append({"tool": "list_sites", "endpoint": "sites.list", "result": result})
        is_error = result.get("isError", False)
        if not is_error:
            content = result.get("content", [])
            for c in content:
                if c.get("type") == "text":
                    data = json.loads(c["text"])
                    entries = data.get("data", {}).get("siteEntry", [])
                    if entries:
                        site_url = entries[0].get("siteUrl")
                        print(f"Found property: {site_url}")
        else:
            print(f"list_sites failed: {result}")
        print()

        # Helper to run a tool
        async def run(name: str, base_args: dict, endpoint: str, call_id: int):
            args = dict(base_args)
            if "site_url" in args and args["site_url"] is None and site_url:
                args["site_url"] = site_url
            if "inspection_url" in args and args["inspection_url"] is None and site_url:
                args["inspection_url"] = f"https://www.devstackio.com/"
            if "feedpath" in args and args["feedpath"] is None and site_url:
                args["feedpath"] = f"https://www.devstackio.com/sitemap.xml"
            if "urls" in args and not args["urls"] and site_url:
                args["urls"] = [f"https://www.devstackio.com/"]

            t0 = time.perf_counter()
            result = await client.call_tool(name, args, call_id)
            elapsed = time.perf_counter() - t0
            is_error = result.get("isError", False)

            # Extract text content
            text = ""
            for c in result.get("content", []):
                if c.get("type") == "text":
                    text = c["text"]
                    break

            RESULTS.append({
                "tool": name,
                "endpoint": endpoint,
                "is_error": is_error,
                "elapsed": round(elapsed, 3),
                "text_preview": text[:200],
                "full_result": result,
            })

            status = "FAIL" if is_error else "OK"
            print(f"[{status}] {name} ({endpoint}) — {elapsed:.3f}s")
            if is_error:
                print(f"       Error: {text[:300]}")
            else:
                print(f"       Response: {text[:200]}")
            print()

        # Run all tools
        call_id = 200
        for name, base_args in TOOLS:
            endpoint = None
            for ep, tname in EXPECTED_ENDPOINTS.items():
                if tname == name:
                    endpoint = ep
                    break
            await run(name, base_args, endpoint or "local", call_id)
            call_id += 1

    finally:
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), timeout=10)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()

    # Summary
    print("=" * 60)
    print("SUMMARY")
    print("=" * 60)
    ok_count = sum(1 for r in RESULTS if not r.get("is_error"))
    err_count = sum(1 for r in RESULTS if r.get("is_error"))
    print(f"Total tools tested: {len(RESULTS)}")
    print(f"Passed: {ok_count}")
    print(f"Failed: {err_count}")
    print()

    # Endpoint coverage
    covered_endpoints = {r["endpoint"] for r in RESULTS if r["endpoint"] and not r.get("is_error")}
    missed_endpoints = set(EXPECTED_ENDPOINTS.keys()) - covered_endpoints
    print(f"Google API endpoints covered: {len(covered_endpoints)}/10")
    for ep in sorted(EXPECTED_ENDPOINTS.keys()):
        marker = "✓" if ep in covered_endpoints else "✗"
        print(f"  {marker} {ep}  ←  {EXPECTED_ENDPOINTS[ep]}")
    if missed_endpoints:
        print(f"\nMISSED ENDPOINTS: {missed_endpoints}")
    else:
        print("\nAll 10 Google Search Console API endpoints are covered!")

    return 0 if err_count == 0 and not missed_endpoints else 1


if __name__ == "__main__":
    exit_code = asyncio.run(main())
    sys.exit(exit_code)
