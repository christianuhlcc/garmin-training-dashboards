# Personal MCP server

Christian's own data for Claude (claude.ai web, Desktop, iOS, Claude Code), read-only, behind OAuth.
Live at **https://mcp.uhl-steine-scherben.org/mcp** (Streamable HTTP). Runs on the shopmate EC2 instance next to the
logbook (`deploy/server/setup.sh`, section "personal MCP server").

## Sources and tools

| Source | Scope | Tools | Data |
|---|---|---|---|
| `logbook` | `logbook:read` | `logbook_list_pages`, `logbook_read_page(page)`, `logbook_read_year(year)` | The dashboards' `.md` twins, `next` (the next workout with sets and weights) and one `year-<year>.md` per calendar year (`/srv/garmin/site/*.md`, rebuilt after every sync) |

Adding a source: `pmcp/sources/<name>.py` with a `Source` (tools named `<name>_<verb>`, scope `<name>:read`), listed in
`pmcp/sources/__init__.py`. The server instructions are the sources' paragraphs joined, so Claude learns when to call it.

## Auth

Embedded single-owner OAuth 2.1 server (`pmcp/auth.py`), same origin as `/mcp`:
RFC 9728 metadata (pointer in the 401 `WWW-Authenticate`), RFC 8414 metadata, RFC 7591 registration (only
`https://claude.ai/api/mcp/auth_callback` and loopback `/callback` redirect URIs), PKCE S256, `/login` with the
**logbook password** (same bcrypt hash, from SSM `/garmin/prod/HTPASSWD`), access tokens 1 h, rotating refresh tokens
90 days. Tokens are stored as SHA-256 hashes in `/var/lib/personal-mcp/auth.sqlite3`. Rotating the logbook password
(`deploy/set-secrets.sh --rotate`, then `deploy/deploy.sh`) changes the login password; existing tokens stay valid
until they expire. To revoke every token: stop the service, delete that file, start it.

## Hosting

- `deploy/personal-mcp.service`: throwaway system user (DynamicUser), read-only filesystem. Of `/opt/garmin` and
  `/srv/garmin` it sees only its own code and the published site (allowlist), so no database, metrics, secrets, logs or
  uploads. Listens on the docker gateway, accepts connections from the docker networks only. If shopmate's compose
  network is recreated and its gateway changes (502 on the MCP URL), rerun `deploy/deploy.sh`.
- `deploy/mcp.nginx.conf`: rendered to `/srv/garmin/nginx/mcp.conf` (shopmate's nginx), TLS, 20 req/s, `/login` 10/min.
- DNS + `/garmin/prod/MCP_DOMAIN`: shopmate repo `deploy/terraform/logbook.tf`.
- Logs: `journalctl -u personal-mcp`.

## Adding it to Claude

claude.ai → Customize → Connectors → **Add custom connector** → URL `https://mcp.uhl-steine-scherben.org/mcp`,
OAuth client: "Register automatically" → sign in with the logbook password. It then also works in the iOS app.
Claude Code: `claude mcp add --transport http personal https://mcp.uhl-steine-scherben.org/mcp`.

## Develop

```sh
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest==8.4.2
.venv/bin/python -m pytest -q          # end to end: discovery, DCR, PKCE login, tokens, tool calls, refresh rotation
```
