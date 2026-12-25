"""Offline stdio checks. Pass --reference for the Python executable.

Refresh snapshots with:
uv run --locked python scripts/check_contract.py --reference --capture .venv/Scripts/gsc-console-mcp.exe
"""

import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
CONTRACT = ROOT / "tests" / "contract"
LOCAL = {"doctor", "get_capabilities"}
REGISTERED = LOCAL | {"list_sites", "query_search_analytics", "query_search_analytics_all",
                      "inspect_url", "inspect_urls"}
ENDPOINTS = [
    "sites.list", "sites.get", "sites.add", "sites.delete",
    "sitemaps.list", "sitemaps.get", "sitemaps.submit", "sitemaps.delete",
    "searchanalytics.query", "urlInspection.index.inspect",
]
PROTOCOL = "2025-11-25"


def save(filename, data):
    CONTRACT.mkdir(parents=True, exist_ok=True)
    (CONTRACT / filename).write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def environment():
    return {k: v for k, v in os.environ.items() if not k.upper().startswith("GSC_")}


def collect_cases():
    output = subprocess.check_output(
        ["uv", "run", "--locked", "pytest", "--collect-only", "-q", "-o", "addopts="],
        cwd=ROOT, env=environment(), text=True, encoding="utf-8",
    )
    cases = [line for line in output.splitlines() if line.startswith("tests/") and "::" in line]
    counts = {}
    for case in cases:
        module = case.split("::", 1)[0].removeprefix("tests/test_").removesuffix(".py")
        counts[module] = counts.get(module, 0) + 1
    assert len(set(cases)) == 117 and counts == {
        "analytics": 10, "auth": 17, "batch_limits": 5, "client_sites_sitemaps": 17,
        "inspection": 9, "pagination_limits": 16, "server": 34, "transport_reliability": 9,
    }, counts
    save("cases.json", cases)


async def check(args, flags, expected, capture=False):
    proc = await asyncio.create_subprocess_exec(
        args.executable, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        env=environment() | flags,
    )

    async def send(method, params, request_id=None):
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if request_id is not None:
            message["id"] = request_id
        proc.stdin.write(json.dumps(message).encode() + b"\n")
        await proc.stdin.drain()
        if request_id is not None:
            line = await asyncio.wait_for(proc.stdout.readline(), 20)
            if not line:
                code = await asyncio.wait_for(proc.wait(), 10)
                raise AssertionError(f"EOF during {method}, exit code {code}")
            response = json.loads(line)
            assert response["jsonrpc"] == "2.0" and response["id"] == request_id, response
            assert "error" not in response, response
            return response["result"]

    try:
        info = await send("initialize", {
            "protocolVersion": PROTOCOL, "capabilities": {},
            "clientInfo": {"name": "offline-contract", "version": "1"},
        }, 1)
        assert info["protocolVersion"] == PROTOCOL and "tools" in info["capabilities"], info
        server = info["serverInfo"]
        assert server["name"] == "gsc-console-mcp" and server["version"], server
        if not args.reference:
            assert "rust" in server["version"].lower(), server
        await send("notifications/initialized", {})
        listing = await send("tools/list", {}, 2)
        assert not listing.get("nextCursor")
        tools = {tool["name"]: tool for tool in listing["tools"]}
        assert len(tools) == len(listing["tools"])
        if capture:
            assert len(tools) == 14 and LOCAL <= tools.keys()
            save("tools.json", tools)
        reference = json.loads((CONTRACT / "tools.json").read_text(encoding="utf-8"))
        assert tools.keys() == (reference.keys() if args.reference else REGISTERED), tools.keys()
        for name, tool in tools.items():
            for field in ("inputSchema", "outputSchema", "annotations", "title"):
                assert tool[field] == reference[name][field], (name, field, tool[field])
            if name in REGISTERED - LOCAL:
                assert tool["description"] == reference[name]["description"], name

        auth = dict(zip(("credentials_path_set", "allow_write", "allow_destructive"), expected))
        results = {
            "doctor": dict(auth, auth_mode="service_account", tool_count=len(tools),
                           version=server["version"]),
            "get_capabilities": dict(auth=dict(auth, mode="service_account"),
                                     tools=sorted(tools), endpoints=ENDPOINTS if args.reference else [ENDPOINTS[0], *ENDPOINTS[-2:]]),
        }
        for i, (name, value) in enumerate(results.items(), 3):
            result = await send("tools/call", {"name": name, "arguments": {}}, i)
            assert not result.get("isError"), result
            text, = result["content"]
            assert text["type"] == "text", text
            for actual in (result["structuredContent"], json.loads(text["text"])):
                # Python's ordinary equality treats booleans and 0/1 as interchangeable.
                assert json.dumps(actual, sort_keys=True) == json.dumps(value, sort_keys=True), actual
        if not args.reference:
            # TestLoadCredentials::test_falls_back_to_env_path: use a known absent file.
            result = await send("tools/call", {"name": "list_sites", "arguments": {}}, 5)
            message = result["content"][0]["text"]
            assert result["isError"] and "GSC_CREDENTIALS_PATH" in message, result
            assert ("not found" if expected[0] else "No credentials path") in message, result
        site = {"site_url": "sc-domain:example.org"}
        dates = dict(site, start_date="2026-02-29", end_date="2026-03-01")
        for i, (name, arguments, hint) in enumerate([
            ("query_search_analytics", dates, "calendar date"),
            ("query_search_analytics_all", dict(dates, start_date="2026-03-02"), "after"),
            ("inspect_url", dict(site, inspection_url="https://example.org:65536"), "inspection_url"),
            ("inspect_urls", {"site_url": "sc-domain:-invalid", "urls": []}, "siteUrl"),
        ], 6):
            result = await send("tools/call", {"name": name, "arguments": arguments}, i)
            assert result["isError"] and hint in result["content"][0]["text"], result
        if not args.reference:
            result = await send("tools/call", {"name": "inspect_urls",
                                "arguments": dict(site, urls=["relative"])}, 10)
            batch = {"endpoint": ENDPOINTS[-1], "count": 1, "truncated": False, "results": [
                {"url": "relative", "ok": False, "error": "Expected an absolute HTTP or HTTPS URL"}
            ]}
            assert not result.get("isError"), result
            for actual in (result["structuredContent"], json.loads(result["content"][0]["text"])):
                assert json.dumps(actual, sort_keys=True) == json.dumps(batch, sort_keys=True), actual
        proc.stdin.close()
        assert await asyncio.wait_for(proc.stdout.read(), 10) == b"", "unexpected stdout"
        assert await asyncio.wait_for(proc.wait(), 10) == 0, proc.returncode
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable")
    parser.add_argument("--reference", action="store_true")
    parser.add_argument("--capture", action="store_true")
    args = parser.parse_args()
    if args.capture:
        if not args.reference:
            parser.error("capture requires --reference")
        collect_cases()
    await check(args, {}, (False, False, False), args.capture)
    with tempfile.TemporaryDirectory() as directory:
        await check(args, {"GSC_CREDENTIALS_PATH": str(Path(directory) / "synthetic-missing.json"),
                           "GSC_ALLOW_WRITE": " TrUe ", "GSC_ALLOW_DESTRUCTIVE": "yes"},
                    (True, True, False))
    await check(args, {"GSC_ALLOW_WRITE": "on", "GSC_ALLOW_DESTRUCTIVE": "1"},
                (False, False, True))
    print("PASS: discovery, diagnostics, analytics, inspection, clean stdout and EOF (3 environments)")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O to enable contract assertions")
    asyncio.run(main())
