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
    from app.search_strategy_settings import get_search_strategy_settings_repository

    os.environ["AIMETON_RUNTIME_DB"] = "/tmp/search-probe.sqlite3"
    get_search_strategy_settings_repository().ensure_bootstrap_default()
    for currency in ("RUB", "USD"):
        os.environ.pop("AIMETON_MCP_BUDGET_" + currency, None)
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
        print(
            "local provider state",
            status["strategy"],
            status["order"],
            status["allowed"],
            flush=True,
        )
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
        attempts = [a for a in data["attempts"] if a["state"] != "skipped"]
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
