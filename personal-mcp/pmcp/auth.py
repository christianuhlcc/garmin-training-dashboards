"""Single-owner OAuth 2.1 authorization server for the personal MCP server (embedded, same origin).

Flow (claude.ai, Claude Desktop/iOS, Claude Code): the client registers itself (RFC 7591 DCR, only with an allowed
redirect URI), is sent to /authorize, which redirects to /login. The owner enters the password; /login issues an
authorization code and redirects back to the client, which exchanges it (PKCE S256, checked by the SDK) for an access
token (1 h) and a rotating refresh token (90 days).

Storage: SQLite in the state dir. Tokens are stored only as SHA-256 hashes; codes and pending logins live in memory
(minutes). There is exactly one user, so a token carries no further identity: subject = "owner".
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import re
import secrets
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

import bcrypt
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

ACCESS_TTL_S = 3600
REFRESH_TTL_S = 90 * 86400
CODE_TTL_S = 300
LOGIN_TTL_S = 600
MAX_CLIENTS = 50
SUBJECT = "owner"

# Redirect URIs a client may register: Claude's hosted apps (web, desktop, mobile) and Claude Code's loopback.
CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback"
LOOPBACK_RE = re.compile(r"^http://(localhost|127\.0\.0\.1)(:\d{1,5})?/callback$")


def allowed_redirect(uri: str) -> bool:
    return uri == CLAUDE_CALLBACK or bool(LOOPBACK_RE.match(uri))


def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


SCHEMA = """
CREATE TABLE IF NOT EXISTS clients (client_id TEXT PRIMARY KEY, info TEXT NOT NULL, created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS tokens (
    hash TEXT PRIMARY KEY, kind TEXT NOT NULL, client_id TEXT NOT NULL, scopes TEXT NOT NULL,
    resource TEXT, expires_at INTEGER NOT NULL, pair TEXT);
CREATE INDEX IF NOT EXISTS idx_tokens_exp ON tokens (expires_at);
"""


@dataclass
class PendingLogin:
    client_id: str
    params: AuthorizationParams
    scopes: list[str]
    expires_at: float


@dataclass
class OwnerAuthProvider:
    """OAuthAuthorizationServerProvider for one owner with one password (bcrypt hash)."""

    db_path: Path
    password_hash: bytes
    issuer: str
    scopes: list[str]
    _pending: dict[str, PendingLogin] = field(default_factory=dict)
    _codes: dict[str, AuthorizationCode] = field(default_factory=dict)

    def __post_init__(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript(SCHEMA)

    def _db(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.db_path)
        db.execute("PRAGMA journal_mode=WAL")
        return db

    # -- clients
    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        with self._db() as db:
            row = db.execute("SELECT info FROM clients WHERE client_id = ?", (client_id,)).fetchone()
        return OAuthClientInformationFull.model_validate_json(row[0]) if row else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        uris = [str(u) for u in client_info.redirect_uris or []]
        if not uris or not all(allowed_redirect(u) for u in uris):
            raise RegistrationError(error="invalid_redirect_uri",
                                    error_description="only Claude's callback and loopback /callback are allowed")
        # One owner, one level of access: every client may ask for every scope (Claude adds offline_access when the
        # metadata lists it, and the SDK checks /authorize scopes against the registered ones).
        client_info.scope = " ".join([*self.scopes, "offline_access"])
        with self._db() as db:
            if db.execute("SELECT COUNT(*) FROM clients").fetchone()[0] >= MAX_CLIENTS:
                db.execute("DELETE FROM clients WHERE client_id IN (SELECT client_id FROM clients c WHERE NOT EXISTS "
                           "(SELECT 1 FROM tokens t WHERE t.client_id = c.client_id) ORDER BY created_at LIMIT 10)")
                if db.execute("SELECT COUNT(*) FROM clients").fetchone()[0] >= MAX_CLIENTS:
                    raise RegistrationError(error="invalid_client_metadata", error_description="too many clients")
            db.execute("INSERT OR REPLACE INTO clients VALUES (?, ?, ?)",
                       (client_info.client_id, client_info.model_dump_json(), int(time.time())))

    # -- authorization: park the request, send the browser to the login page
    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        scopes = params.scopes or list(self.scopes)
        if not set(scopes) <= set(self.scopes) | {"offline_access"}:
            raise AuthorizeError(error="invalid_scope", error_description=f"supported: {' '.join(self.scopes)}")
        self._expire()
        req = secrets.token_urlsafe(24)
        self._pending[req] = PendingLogin(client.client_id, params, [s for s in scopes if s != "offline_access"],
                                          time.time() + LOGIN_TTL_S)
        return f"{self.issuer.rstrip('/')}/login?req={req}"

    def check_password(self, password: str) -> bool:
        try:
            return bcrypt.checkpw(password.encode(), self.password_hash)
        except ValueError:
            return False

    def complete_login(self, req: str) -> str | None:
        """Password accepted: issue the code, return the client's redirect URL (None if the request expired)."""
        self._expire()
        p = self._pending.pop(req, None)
        if p is None:
            return None
        code = secrets.token_urlsafe(32)
        self._codes[code] = AuthorizationCode(
            code=code, scopes=p.scopes, expires_at=time.time() + CODE_TTL_S, client_id=p.client_id,
            code_challenge=p.params.code_challenge, redirect_uri=p.params.redirect_uri,
            redirect_uri_provided_explicitly=p.params.redirect_uri_provided_explicitly,
            resource=p.params.resource, subject=SUBJECT)
        return construct_redirect_uri(str(p.params.redirect_uri), code=code, state=p.params.state)

    def pending(self, req: str) -> PendingLogin | None:
        self._expire()
        return self._pending.get(req)

    def _expire(self):
        now = time.time()
        for d in (self._pending, self._codes):
            for k in [k for k, v in d.items() if v.expires_at < now]:
                d.pop(k, None)

    # -- codes and tokens
    async def load_authorization_code(self, client: OAuthClientInformationFull, authorization_code: str):
        self._expire()
        c = self._codes.get(authorization_code)
        return c if c and c.client_id == client.client_id else None

    async def exchange_authorization_code(self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode) -> OAuthToken:
        if self._codes.pop(authorization_code.code, None) is None:
            raise TokenError(error="invalid_grant", error_description="code already used or expired")
        return self._issue(client.client_id, authorization_code.scopes, authorization_code.resource)

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        row = self._row(refresh_token, "refresh")
        if not row or row["client_id"] != client.client_id:
            return None
        return RefreshToken(token=refresh_token, client_id=row["client_id"], scopes=row["scopes"],
                            expires_at=row["expires_at"], resource=row["resource"], subject=SUBJECT)

    async def exchange_refresh_token(self, client: OAuthClientInformationFull, refresh_token: RefreshToken,
                                     scopes: list[str]) -> OAuthToken:
        with self._db() as db:  # rotation: the old refresh token and its access token die with this response
            row = db.execute("SELECT pair FROM tokens WHERE hash = ? AND kind = 'refresh'", (_h(refresh_token.token),)).fetchone()
            if row is None:
                raise TokenError(error="invalid_grant", error_description="refresh token no longer valid")
            db.execute("DELETE FROM tokens WHERE hash IN (?, ?)", (_h(refresh_token.token), row[0]))
        keep = [s for s in (scopes or refresh_token.scopes) if s in refresh_token.scopes]
        return self._issue(client.client_id, keep, refresh_token.resource)

    async def load_access_token(self, token: str) -> AccessToken | None:
        row = self._row(token, "access")
        if not row:
            return None
        return AccessToken(token=token, client_id=row["client_id"], scopes=row["scopes"], expires_at=row["expires_at"],
                           resource=row["resource"], subject=SUBJECT)

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        with self._db() as db:
            row = db.execute("SELECT pair FROM tokens WHERE hash = ?", (_h(token.token),)).fetchone()
            db.execute("DELETE FROM tokens WHERE hash IN (?, ?)", (_h(token.token), row[0] if row else ""))

    def _issue(self, client_id: str, scopes: list[str], resource: str | None) -> OAuthToken:
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        now = int(time.time())
        with self._db() as db:
            db.execute("DELETE FROM tokens WHERE expires_at < ?", (now,))
            db.executemany("INSERT INTO tokens VALUES (?, ?, ?, ?, ?, ?, ?)", [
                (_h(access), "access", client_id, json.dumps(scopes), resource, now + ACCESS_TTL_S, _h(refresh)),
                (_h(refresh), "refresh", client_id, json.dumps(scopes), resource, now + REFRESH_TTL_S, _h(access))])
        return OAuthToken(access_token=access, expires_in=ACCESS_TTL_S, scope=" ".join(scopes), refresh_token=refresh)

    def _row(self, token: str, kind: str) -> dict | None:
        with self._db() as db:
            r = db.execute("SELECT client_id, scopes, resource, expires_at FROM tokens WHERE hash = ? AND kind = ?",
                           (_h(token), kind)).fetchone()
        if not r or r[3] < time.time():
            return None
        return {"client_id": r[0], "scopes": json.loads(r[1]), "resource": r[2], "expires_at": r[3]}


# ------------------------------------------------------------------------------------------- login page

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>Personal MCP: sign in</title>
<style>
 :root{{color-scheme:light dark;--bg:#f6f5f2;--card:#fff;--ink:#1d1d1f;--muted:#6b6b70;--line:#d9d7d2;--accent:#2f5fd0;--bad:#b3261e}}
 @media (prefers-color-scheme:dark){{:root{{--bg:#151517;--card:#1f1f22;--ink:#ececef;--muted:#a0a0a8;--line:#3a3a40;--accent:#7aa2ff;--bad:#ff8a80}}}}
 body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.45 system-ui,-apple-system,sans-serif;display:grid;place-items:center;min-height:100vh}}
 main{{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:28px 24px;width:min(360px,calc(100vw - 32px));box-sizing:border-box}}
 h1{{font-size:20px;margin:0 0 6px}} p{{margin:0 0 18px;color:var(--muted);font-size:14px}}
 label{{display:block;font-size:14px;margin-bottom:6px}}
 input{{width:100%;box-sizing:border-box;font:inherit;padding:10px 12px;border:1px solid var(--line);border-radius:8px;background:transparent;color:inherit}}
 button{{margin-top:16px;width:100%;font:inherit;font-weight:600;padding:10px;border:0;border-radius:8px;background:var(--accent);color:#fff;cursor:pointer}}
 .err{{color:var(--bad);font-size:14px;margin:12px 0 0}}
</style></head><body><main>
<h1>Personal MCP</h1><p>{client} wants read access to: {scopes}.</p>
<form method="post" action="/login"><input type="hidden" name="req" value="{req}">
<label for="pw">Password</label><input id="pw" name="password" type="password" autocomplete="current-password" autofocus required>
<button type="submit">Allow</button>{error}</form></main></body></html>"""


def login_routes(provider: OwnerAuthProvider):
    async def login(request: Request) -> Response:
        if request.method == "GET":
            req = request.query_params.get("req", "")
            p = provider.pending(req)
            if p is None:
                return HTMLResponse("This sign-in link has expired. Start again from Claude.", status_code=400)
            return _page(provider, req, p)
        form = await request.form()
        req, pw = str(form.get("req", "")), str(form.get("password", ""))
        p = provider.pending(req)
        if p is None:
            return HTMLResponse("This sign-in link has expired. Start again from Claude.", status_code=400)
        ok = await asyncio.to_thread(provider.check_password, pw)
        if not ok:
            await asyncio.sleep(1.0)
            return _page(provider, req, p, error="Wrong password.", status=401)
        target = provider.complete_login(req)
        if target is None:
            return HTMLResponse("This sign-in link has expired. Start again from Claude.", status_code=400)
        return RedirectResponse(target, status_code=302)

    return login


def _page(provider: OwnerAuthProvider, req: str, p: PendingLogin, error: str = "", status: int = 200) -> HTMLResponse:
    uri = str(p.params.redirect_uri)
    client = "Claude" if uri == CLAUDE_CALLBACK else "Claude Code (on this computer)" if LOOPBACK_RE.match(uri) else "A client"
    body = PAGE.format(client=html.escape(client), scopes=html.escape(", ".join(p.scopes) or "nothing"),
                       req=html.escape(req), error=f'<p class="err">{html.escape(error)}</p>' if error else "")
    return HTMLResponse(body, status_code=status, headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY",
                                                            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                                                            # browsers apply form-action to the redirect after the POST too
                                                            "form-action 'self' https://claude.ai http://localhost:* http://127.0.0.1:*"})
