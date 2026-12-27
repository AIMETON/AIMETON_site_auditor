# MCP-SEARCH-01 · Auditor #1037

Dedicated Streamable HTTP endpoint `/mcp-search/` on the Auditor host. Use
HTTPS and a separate random bearer token (at least 32 ASCII characters)
injected as AIMETON_MCP_SEARCH_TOKEN through the deployment secret store.
No default credential. An absent credential or reuse of the admin credential
denies access. Do not copy upstream keys into clients. Keep the public and
administrative profiles separate. Revoke by removing the scoped secret and
restarting the service through the deployment process.

Only public queries are permitted. web_search(query, limit=10, language="ru-RU")
accepts 1–400 characters, 1–20 results and a language like en or en-US.
SearchGateway uses a separate memory cache (60 s), quota counter per process
(SEARCH_QUOTA_SEARXNG), circuit and one scheduled SearXNG provider. No paid
fallback. The trusted network must resolve SEARXNG_BASE_URL=http://searxng:8080.
Form POST keeps queries out of URLs. No persistent Auditor trace. Search engines
still receive the query. Results are untrusted. A cache hit does not demonstrate
provider execution or freshness. A degraded response can include partial results
or an empty attempt. Unavailable includes failures and policy skips. Inspect attempts.
search_status() reports local state only. It never makes a live provider request.

Run python -m pytest tests/test_search_mcp.py. In an isolated container on
the trusted Stage network run python -m scripts.probe_search_mcp with the
internal base URL set. This checks an ephemeral MCP profile and real upstream
using a synthetic public query. A successful probe is not proof of deployment,
public TLS, secret provisioning, Claude Code discovery or production readiness.
External client acceptance requires a separate authorized live call.
