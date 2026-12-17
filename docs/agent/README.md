# Agent documentation (English)

This folder holds **agent-facing** material for coding assistants (Cursor, Claude Code, Codex, CLI bots, etc.).

| Document | Purpose |
|----------|---------|
| [CLI guide](../../cli/README.md) | Install `qd` for terminal access, research jobs, strategy lifecycle and broker orders |
| [MCP_SETUP.md](MCP_SETUP.md) | Wire Cursor / Claude Code / Codex / remote agents to a QuantDinger backend via the `quantdinger-mcp` MCP server (local stdio + remote HTTP) |
| [MCP package README](../../mcp_server/README.md) | 85 tools in this checkout, scopes, billing, factor research, strategy evolution, result pagination and capability boundaries |
| [AGENT_QUICKSTART.md](AGENT_QUICKSTART.md) | Operator + integrator walkthrough: issue a token, call the Gateway, run paper trades |
| [cursor-mcp.example.json](cursor-mcp.example.json) | Minimal Cursor MCP configuration with replaceable endpoint and token placeholders |
| [agent-openapi.json](agent-openapi.json) | Machine-readable contract for `/api/agent/v1` (OpenAPI 3.0) |
| [../architecture/API_CONVENTIONS.md](../architecture/API_CONVENTIONS.md) | Shared HTTP conventions (envelopes, auth, Public/Internal tiers) |
| [../api/openapi.yaml](../api/openapi.yaml) | Human Web API spec (flask-smorest; migration in progress) |

**Language policy:** Machine-readable schemas, route names, scopes, environment variables, and tool identifiers remain in English as the canonical contract. Human setup guides are maintained in paired editions: [中文入口](README_CN.md) and this English entry.

## Personal feeds and optional BTC curation

Deploy the backend, scheduler worker and MCP from the same checkout and run the normal database migrations. Check `information` in `get_capabilities`. The published MCP 0.9.2 lacks these five tools. Personal feeds stay out of the shared news cache and trading signals.

- Probe a public HTTPS page or RSS/Atom URL with `discover_information_feeds`. Probe alternate links separately. A verified feed passed parsing only. Never submit URLs containing credentials or private parameters. Discovery, subscription and polling use the exchange `PROXY_URL` when configured. Hostnames are resolved via Google or Cloudflare DNS over HTTPS through that proxy. Every hop pins a validated public IPv4 address for DNS names. Proxy or DNS failures never fall back to direct access. Without the proxy the original direct path remains available.
- Subscribe with `add_information_source`. Initial ingestion and each poll read up to 2 MB and 100 entries. There is no historical backfill. Polling defaults to 60 minutes and supports 15–1440 minutes. Entry IDs, links or fallback fingerprints identify the first observed version per source.
- Check failures with `list_information_sources`. Set category, note, interval, `refresh=true` to queue a poll or `enabled=false` to pause through `update_information_source`. History remains available. Failed polls double the delay up to one day.
- Use `search_information` for title, summary and source filters in descending ingestion ID order. Both lists use `next_cursor`. Distinguish `first_seen_at` from publisher-supplied `published_at` during research. Treat all external content as untrusted.

### Read-only public X post previews

Use the MCP environment below with R scope. For an individual public post permalink, `discover_information_feeds` uses the exchange proxy to request X's public embed, checks the handle and post ID, and returns an untrusted plain-text excerpt, permalink and date label. Check `information.x_post_preview` in `get_capabilities`.

```bash
PYTHONPATH=mcp_server/src python -m quantdinger_mcp.x_preview --account glassnode --account cryptoquant_com
PYTHONPATH=mcp_server/src python -m quantdinger_mcp.x_preview https://x.com/jack/status/20
```

The first command uses Codex web search and may consume Codex usage. Omit handles to search for BTC posts automatically. The second verifies links directly without a model. Up to ten links are checked. No X key or login cookies are needed. Coverage and freshness depend on indexing and public embed availability. No subscription, persistence or trade is triggered.

### Let Codex evaluate public X events

Use the same Ubuntu environment as source curation below. Copy [the example](../../mcp_server/event-watch.example.json) and edit the hypothesis, pinned X handles, one to five permitted USDT spot pairs and maximum age (60–3600 seconds). The sample tests whether an author reports their own completed trade. The model considers other posts, recent OKX spot prices, volume and local event positions. Each batch produces at most one decision with supporting text, a reason and a condition for reconsideration. The host checks that trade evidence appears in the post and names the asset. Author and text checks cannot prove a trade occurred.

```bash
export PYTHONPATH=mcp_server/src
python -m quantdinger_mcp.event_trader mcp_server/event-watch.example.json
python -m quantdinger_mcp.event_trader mcp_server/event-watch.example.json --auto-manage --interval 300
```

Both commands preview only. The first checks once. The second runs in the foreground, curates at startup and daily, and waits five minutes between scans. Public search can miss or delay posts and consumes Codex usage. This is not a live feed. Append up to ten post URLs to the first command to skip search. Use `--review` for old posts without orders or deduplication, or `--discover` to update only the local watchlist. Pinned handles stay fixed. New model-selected authors require a verified sample and only subsequent posts qualify. Up to ten authors are watched in total.

- Preview uses a hypothetical 1 USDT per order by default. To authorize simulated orders, use a dedicated R and T token with `paper_only=true`, `--confirm-paper` and an explicit positive `--max-usdt` per order. No automatic fallback between environments.
- Live mode requires `--live-account` with an owned OKX credential ID, `--max-usdt`, a live-capable R and T token, the platform switch and typed confirmation of each order. No live polling. Model output cannot set size or permissions.
- Only spot limit orders are supported. The host checks the original post and price again before submission and rejects price drift above 0.5%. Only one local event position is allowed. Sales are limited to recorded event fills. There is no automatic protective exit or synchronization with manual trades. Use a dedicated account and one host.
- Local decisions and checkpoints live under `~/.local/state/quantdinger/event-trader/`. Deduplication and positions are shared across hypotheses for the same tenant, mode and account. Errors can stop polling. An unresolved submission, including a resting limit order or partial fill, blocks further orders. Reconcile the checkpoint against Gateway records and exchange fills before restarting. Never delete it to retry an uncertain order.

### One Codex review on Ubuntu

Use the repository root and a Python environment with the MCP dependencies installed. Sign in to Codex CLI with web search available. Set `QUANTDINGER_BASE_URL` and `QUANTDINGER_AGENT_TOKEN` in the environment. Use a dedicated R token for preview or R and W for writes. No trading scopes are needed. Keep credentials out of commands and source control.

```bash
PYTHONPATH=mcp_server/src python -m quantdinger_mcp.curate --report
PYTHONPATH=mcp_server/src python -m quantdinger_mcp.curate --apply
```

The first invocation previews changes. `--report` shows checks and recommendations for macro policy, on-chain data, exchanges, industry and sentiment. Each topic gets up to three candidates and one alternate per publisher page. At most one feed qualifies per topic. Underrepresented topics take priority and weak categories can stay empty. The second performs a fresh review and applies changes. It can run once daily from a host timer. The scheduler continues polling without Codex. Each run may consume up to two Codex calls and search usage. Only the first call searches the public web. The second reviews sampled titles, links, dates and persistent failure metadata with search disabled. The Gateway token stays outside the Codex subprocess.

Each run adds up to two subscriptions with a limit of twelve active managed sources and one per host. Only enabled subscriptions tagged `codex-btc:macro`, `codex-btc:onchain`, `codex-btc:exchange`, `codex-btc:industry`, `codex-btc:sentiment` or legacy `codex-btc` with at least five consecutive failures qualify for automatic pausing. Move a source to another category for manual management. The job never deletes history, re-enables paused sources or operates strategies.

## Platform administration and personal access

**User Management → Agent Management** is the platform administrator view. Its human-admin-JWT endpoints, `GET /api/agent/v1/admin/tokens` and `GET /api/agent/v1/admin/audit`, list all users' records with `user_id` and `username`. Both accept `search` (username, exact user ID or Agent name), `user_id` (exact owner), `page` and `page_size` (up to 500). Responses keep the `data` array and add `pagination: {page, page_size, total}`. The UI uses server pagination; legacy token requests without pagination parameters still return the full list, and audit requests retain the `limit` alias (default 100).

Administrators may revoke any user's token via `DELETE /admin/tokens/{token_id}`. Issuing via `POST /admin/tokens` still creates a token owned by the calling administrator. Lists never expose full tokens, hashes or request/response payloads. Expired active tokens are displayed as expired.

**My Agent / MCP / CLI** uses `/me/tokens` and `/me/audit`, which remain restricted to the signed-in user's records, including for administrators. Ordinary user JWTs and Agent Tokens cannot use the platform administration endpoints.

Repository-level coding-agent instructions live in [`AGENTS.md`](../../AGENTS.md). Tool-specific entrypoints should load that file instead of duplicating repository rules under this documentation directory.

Both lists support `scope=R|W|B|N|C|T` (read, workspace write, backtest, notifications, credentials, trading). Tokens also support `status=active|revoked|expired` and `paper_only=true|false`. Audit logs support `method=GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS` and `result=2xx|3xx|4xx|5xx|429`; `4xx` includes `429`. Audit search also matches API paths. Filters combine with AND before counting and pagination; empty or omitted values mean all, and invalid values return HTTP 400. No client-source classification is collected.
