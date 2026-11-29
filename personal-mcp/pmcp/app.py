"""Personal MCP server: one owner's data for Claude (web, desktop, iOS, Claude Code), behind OAuth.

    PMCP_ISSUER=https://mcp.uhl-steine-scherben.org PMCP_PASSWORD_HASH_FILE=... PMCP_STATE_DIR=... \\
        .venv/bin/python -m pmcp.app        # serves on PMCP_BIND:PMCP_PORT (default 127.0.0.1:8765)

Endpoints: /mcp (Streamable HTTP, bearer token), /.well-known/oauth-protected-resource[/mcp] (RFC 9728),
/.well-known/oauth-authorization-server (RFC 8414), /register (RFC 7591), /authorize, /token, /revoke, /login, /healthz.
"""

from __future__ import annotations

import os
from pathlib import Path

from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response

from pmcp.auth import OwnerAuthProvider, login_routes
from pmcp.sources import all_sources

VERSION = "1.0.0"


def config_from_env() -> dict:
    hash_file = os.environ.get("PMCP_PASSWORD_HASH_FILE") or (
        Path(os.environ["CREDENTIALS_DIRECTORY"]) / "password_hash" if os.environ.get("CREDENTIALS_DIRECTORY") else None)
    if not hash_file:
        raise SystemExit("PMCP_PASSWORD_HASH_FILE (or a systemd credential 'password_hash') is required")
    raw = Path(hash_file).read_text().strip()
    return {
        "issuer": os.environ.get("PMCP_ISSUER", "http://localhost:8765").rstrip("/"),
        # htpasswd line ("user:$2y$...") or a bare bcrypt hash
        "password_hash": raw.split(":", 1)[1] if ":" in raw and not raw.startswith("$") else raw,
        "state_dir": Path(os.environ.get("PMCP_STATE_DIR") or os.environ.get("STATE_DIRECTORY") or "./state"),
        "logbook_dir": os.environ.get("PMCP_LOGBOOK_DIR", "/srv/garmin/site"),
        "bind": os.environ.get("PMCP_BIND", "127.0.0.1"),
        "port": int(os.environ.get("PMCP_PORT", "8765")),
    }


def build(config: dict):
    """The Starlette app. Separate from main() so tests can drive it in-process."""
    issuer = config["issuer"]
    resource = f"{issuer}/mcp"
    sources = all_sources(config)
    scopes = [s.scope for s in sources]
    provider = OwnerAuthProvider(db_path=config["state_dir"] / "auth.sqlite3",
                                 password_hash=config["password_hash"].encode(), issuer=issuer, scopes=scopes)
    mcp = MCPServer(
        name="personal-mcp", title="Personal MCP", version=VERSION,
        description="Read-only access to one person's own data (currently: training logbook).",
        instructions="This server holds the user's own personal data, read-only.\n\n" + "\n\n".join(s.instructions for s in sources),
        auth_server_provider=provider,
        auth=AuthSettings(
            issuer_url=issuer, resource_server_url=resource, validate_token_resource=False,
            required_scopes=scopes,
            client_registration_options=ClientRegistrationOptions(enabled=True, valid_scopes=scopes + ["offline_access"],
                                                                  default_scopes=scopes + ["offline_access"]),
            revocation_options=RevocationOptions(enabled=True),
        ),
    )
    for s in sources:
        s.register(mcp)

    login = login_routes(provider)

    @mcp.custom_route("/login", methods=["GET", "POST"], include_in_schema=False)
    async def _login(request: Request) -> Response:
        return await login(request)

    @mcp.custom_route("/healthz", methods=["GET"], include_in_schema=False)
    async def _health(request: Request) -> Response:
        return PlainTextResponse("ok")

    # RFC 9728 fallback path (Claude probes /.well-known/oauth-protected-resource/mcp first, then this one)
    @mcp.custom_route("/.well-known/oauth-protected-resource", methods=["GET"], include_in_schema=False)
    async def _prm(request: Request) -> Response:
        return JSONResponse({"resource": resource, "authorization_servers": [issuer], "scopes_supported": scopes,
                             "bearer_methods_supported": ["header"]})

    host = issuer.split("://", 1)[1]
    app = mcp.streamable_http_app(
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[host, "localhost:*", "127.0.0.1:*"],
            allowed_origins=[issuer, "https://claude.ai", "https://claude.com", "http://localhost:*"]),
    )
    return app, provider


def main():
    import uvicorn
    cfg = config_from_env()
    app, _ = build(cfg)
    uvicorn.run(app, host=cfg["bind"], port=cfg["port"], proxy_headers=True, forwarded_allow_ips="*",
                log_level="info", access_log=True)


if __name__ == "__main__":
    main()
