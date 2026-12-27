import secrets
from functools import partial
from urllib.parse import parse_qs

import httpx
import pytest
from mcp.server.transport_security import TransportSecuritySettings

from app import search_mcp as sm
from app.mcp_security import McpSecurityMiddleware


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def reply(request):
        assert request.method == "POST"
        assert str(request.url) == sm.INTERNAL + "/search"
        query = parse_qs(request.content.decode())["q"][0]
        seen.append(query)
        if query.startswith("timeout"):
            raise httpx.ReadTimeout("secret query")
        if query == "redirect":
            return httpx.Response(302, headers={"Location": "https://example.org"})
        if query == "broken":
            return httpx.Response(200, json={"error": "secret query"})
        if query == "empty":
            return httpx.Response(200, json={"results": []})
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": "https://example.org/",
                        "title": "Example",
                        "content": "public",
                    }
                ],
                "unresponsive_engines": [["bing", "timeout"]]
                if query == "partial"
                else [],
            },
        )

    monkeypatch.setenv("SEARXNG_BASE_URL", sm.INTERNAL)
    monkeypatch.delenv("SEARCH_QUOTA_SEARXNG", raising=False)
    sm.search_gateway.cache_clear()
    monkeypatch.setattr(
        sm,
        "PrivateSearxng",
        partial(sm.PrivateSearxng, transport=httpx.MockTransport(reply)),
    )
    yield seen
    sm.search_gateway.cache_clear()


@pytest.mark.asyncio
async def test_profile(calls, monkeypatch, caplog):
    token = secrets.token_hex(32)
    admin = secrets.token_hex(32)
    monkeypatch.setenv("AIMETON_MCP_ADMIN_TOKEN", admin)
    monkeypatch.delenv("AIMETON_MCP_SEARCH_TOKEN", raising=False)
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=["localhost"]
    )
    server = sm.build_search_mcp(security)
    app = McpSecurityMiddleware(server.streamable_http_app(), admin=False, search=True)
    async with (
        server.session_manager.run(),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://localhost",
            headers={"Accept": "application/json, text/event-stream"},
        ) as client,
    ):

        async def rpc(method, **params):
            return await client.post(
                "/",
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            )

        assert (await rpc("tools/list")).status_code == 401
        client.headers["authorization"] = "Bearer " + admin
        monkeypatch.setenv("AIMETON_MCP_SEARCH_TOKEN", admin)
        assert (await rpc("tools/list")).status_code == 401
        monkeypatch.setenv("AIMETON_MCP_SEARCH_TOKEN", token)
        assert (await rpc("tools/list")).status_code == 401
        client.headers["authorization"] = "Bearer " + token
        tools = (await rpc("tools/list")).json()["result"]["tools"]
        assert {t["name"] for t in tools} == {"web_search", "search_status"}
        status = (await rpc("tools/call", name="search_status", arguments={})).json()
        assert status["result"]["structuredContent"]["live_probe"] is False
        for args in ({"limit": 21}, {"query": "", "limit": 2}, {"language": "bad123"}):
            result = await rpc(
                "tools/call", name="web_search", arguments={"query": "test", **args}
            )
            assert result.json()["result"]["isError"]
        assert not calls
        for hit in (False, True):
            result = await rpc(
                "tools/call", name="web_search", arguments={"query": "marker-safe"}
            )
            out = result.json()["result"]["structuredContent"]
            assert out["cache_hit"] is hit and not out["fallback_used"]
            assert out["results"][0]["provider"] == "searxng"
        assert calls == ["marker-safe"]
        assert token not in caplog.text and "marker-safe" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query,reason",
    [
        ("empty", "empty_results"),
        ("timeout", "timeout"),
        ("broken", "protocol_error"),
        ("redirect", "provider_error"),
    ],
)
async def test_failures(calls, query, reason):
    result = await sm.web_search(query)
    assert result["attempts"][0]["reason"] == reason
    assert result["state"] == ("degraded" if query == "empty" else "unavailable")
    assert calls == [query] and not result["fallback_used"]
    assert "secret query" not in str(result)


@pytest.mark.asyncio
async def test_circuit(calls):
    for i in range(3):
        await sm.web_search(f"timeout{i}")
    assert (await sm.web_search("next"))["attempts"][0]["reason"] == "circuit_open"
    assert len(calls) == 3


@pytest.mark.asyncio
async def test_partial(calls):
    result = await sm.web_search("partial")
    assert result["results"] and result["state"] == "degraded"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "key,value",
    [
        ("SEARCH_QUOTA_SEARXNG", "0"),
        ("SEARXNG_BASE_URL", "https://example.com"),
    ],
)
async def test_blocked(calls, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    result = await sm.web_search("blocked")
    assert result["state"] == "unavailable" and not calls


def test_mixed_engine_cooldowns():
    provider = sm.PrivateSearxng(
        sm.INTERNAL, engines=("bing", "startpage"), clock=lambda: 0
    )
    combined = provider._classify_unresponsive(
        [["bing", "timeout"], ["startpage", "Suspended: CAPTCHA"]]
    )
    provider._record_degradation(combined)
    delays = {
        item.upstream: item.retry_after_seconds
        for item in provider.upstream_cooldowns()
    }
    assert delays == {"bing": 60, "startpage": 86400}
