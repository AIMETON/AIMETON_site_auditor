"""One synthetic search on the trusted Stage network, no persistent credentials."""

import asyncio
import os
import secrets
from urllib.parse import urlsplit

import httpx
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette

from app.mcp_security import McpSecurityMiddleware
from app.search_mcp import build_search_mcp


async def probe():
    async with httpx.AsyncClient(trust_env=False, timeout=5) as internal:
        for path in ("/", "/config"):
            try:
                reply = await internal.get("http://searxng:8080" + path)
                print(
                    "internal",
                    path,
                    reply.status_code,
                    reply.elapsed.total_seconds(),
                    flush=True,
                )
                if path == "/config" and reply.is_success:
                    config = reply.json()
                    print(
                        "formats",
                        config.get("formats"),
                        "engines",
                        [
                            (e["name"], e.get("timeout"))
                            for e in config.get("engines", [])
                            if e.get("enabled")
                        ],
                        flush=True,
                    )
            except (httpx.HTTPError, ValueError) as exc:
                print("internal", path, type(exc).__name__, flush=True)
        try:
            form = {
                "q": "Python official documentation",
                "timeout_limit": "9",
                "format": "json",
                "language": "en-US",
                "safesearch": 1,
                "engines": "brave,duckduckgo,google cse,startpage,bing",
            }
            direct = await internal.post(
                "http://searxng:8080/search", data=form, timeout=18
            )
            print(
                "direct",
                direct.status_code,
                direct.headers.get("content-type"),
                flush=True,
            )
            raw = direct.json()
            print(
                "upstream counts",
                len(raw.get("results", [])),
                "engine errors",
                [
                    row[:2]
                    for row in raw.get("unresponsive_engines", [])
                    if isinstance(row, list)
                ],
                "docs hits",
                sum(
                    urlsplit(row.get("url", "")).hostname == "docs.python.org"
                    for row in raw.get("results", [])
                ),
                flush=True,
            )
        except (httpx.HTTPError, ValueError) as exc:
            print("direct", type(exc).__name__, flush=True)
        try:
            extra = await internal.post(
                "http://searxng:8080/search",
                data={
                    "q": "searxng",
                    "language": "en-US",
                    "format": "json",
                    "engines": "wikipedia,wikidata,github,stackoverflow,pypi,arxiv",
                },
                timeout=15,
            )
            data = extra.json()
            print(
                "reference engines",
                len(data.get("results", [])),
                data.get("unresponsive_engines", []),
                [
                    (r.get("engine"), urlsplit(r.get("url", "")).hostname)
                    for r in data.get("results", [])[:10]
                ],
                flush=True,
            )
        except (httpx.HTTPError, ValueError) as exc:
            print("reference", type(exc).__name__, flush=True)
    token = secrets.token_hex(32)
    os.environ["AIMETON_MCP_SEARCH_TOKEN"] = token
    server = build_search_mcp(
        TransportSecuritySettings(
            enable_dns_rebinding_protection=True, allowed_hosts=["localhost"]
        )
    )
    app = Starlette()
    app.mount(
        "/mcp-search",
        McpSecurityMiddleware(server.streamable_http_app(), admin=False, search=True),
    )
    async with (
        server.session_manager.run(),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://localhost",
            headers={"Accept": "application/json, text/event-stream"},
        ) as client,
    ):

        async def rpc(method, **params):
            response = await client.post(
                "/mcp-search/",
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            )
            response.raise_for_status()
            return response.json()["result"]

        unauthorized = await client.post("/mcp-search/", json={})
        if unauthorized.status_code != 401:
            raise RuntimeError("expected search authorization gate")
        client.headers["authorization"] = "Bearer " + token
        await rpc(
            "initialize",
            protocolVersion="2025-03-26",
            capabilities={},
            clientInfo={"name": "stage-probe", "version": "1"},
        )
        listing = await rpc("tools/list")
        if {tool["name"] for tool in listing["tools"]} != {
            "web_search",
            "search_status",
        }:
            raise RuntimeError("wrong tool profile")
        status = (await rpc("tools/call", name="search_status", arguments={}))[
            "structuredContent"
        ]
        print("local provider state", status["providers"][0]["state"], flush=True)
        result = await rpc(
            "tools/call",
            name="web_search",
            arguments={
                "query": "SearXNG search API documentation",
                "language": "en-US",
                "limit": 10,
            },
        )
        data = result["structuredContent"]
        attempts = data["attempts"]
        after = await rpc("tools/call", name="search_status", arguments={})
        print("after", after["structuredContent"]["providers"], flush=True)
        relevant = sum(
            urlsplit(row["url"]).hostname == "docs.searxng.org"
            for row in data["results"]
        )
        print(
            "attempts",
            attempts,
            "results",
            len(data["results"]),
            "official_hits",
            relevant,
        )
        if not (
            len(attempts) == 1
            and attempts[0]["provider"] == "searxng"
            and attempts[0]["state"] == "succeeded"
            and not data["cache_hit"]
            and not data["fallback_used"]
            and relevant
        ):
            raise RuntimeError("no verified fresh SearXNG result")


if __name__ == "__main__":
    asyncio.run(probe())
