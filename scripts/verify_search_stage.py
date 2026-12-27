"""One HTTPS acceptance check. No redirects, no secrets or raw results in logs."""

import http.client
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit


def verify(token):
    host = "stage-auditor.aimeton.ru"

    def rpc(method, auth=True, **params):
        conn = http.client.HTTPSConnection(host, timeout=30)
        try:
            headers = {
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            }
            if auth:
                headers["Authorization"] = "Bearer " + token
            conn.request(
                "POST",
                "/mcp-search/",
                json.dumps(
                    {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
                ),
                headers,
            )
            reply = conn.getresponse()
            print("Stage MCP", method, reply.status, flush=True)
            if not auth:
                if reply.status != 401:
                    raise RuntimeError("expected 401")
                return None
            if reply.status != 200:
                raise RuntimeError("HTTPS request failed")
            return json.loads(reply.read(500000))["result"]
        finally:
            conn.close()

    rpc("tools/list", auth=False)
    rpc(
        "initialize",
        protocolVersion="2025-03-26",
        capabilities={},
        clientInfo={"name": "stage-search-verification", "version": "1"},
    )
    if {t["name"] for t in rpc("tools/list")["tools"]} != {
        "web_search",
        "search_status",
    }:
        raise RuntimeError("unexpected tools")
    state = rpc("tools/call", name="search_status", arguments={})["structuredContent"]
    print("policy", state["strategy"], state["order"], state["allowed"])
    if state["allowed"] != ["searxng"]:
        raise RuntimeError("automated probe requires a SearXNG-only grant")
    result = rpc(
        "tools/call",
        name="web_search",
        arguments={
            "query": "SearXNG search API documentation",
            "language": "en-US",
            "limit": 10,
        },
    )["structuredContent"]
    attempts = [a for a in result["attempts"] if a["state"] != "skipped"]
    hits = sum(
        urlsplit(r["url"]).hostname == "docs.searxng.org" for r in result["results"]
    )
    print("state", result["state"], "official hits", hits, "attempts", attempts)
    if not (
        len(attempts) == 1
        and attempts[0]["provider"] == "searxng"
        and attempts[0]["state"] == "succeeded"
        and hits
        and not result["fallback_used"]
        and not result["cache_hit"]
    ):
        raise RuntimeError("no verified fresh result")


if __name__ == "__main__":
    line = Path(sys.argv[1]).read_text().strip()
    if not re.fullmatch(r"AIMETON_MCP_SEARCH_TOKEN=[a-f0-9]{64}", line):
        raise SystemExit("missing scoped credential")
    verify(line.split("=", 1)[1])
