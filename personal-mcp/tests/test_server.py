"""End to end against a real uvicorn server: discovery, DCR, PKCE login, token, MCP tool call, refresh rotation."""

import base64
import hashlib
import secrets
import socket
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import bcrypt
import httpx2 as httpx
import pytest
import uvicorn

from pmcp.app import build
from pmcp.auth import CLAUDE_CALLBACK, allowed_redirect

PASSWORD = "correct horse battery staple"


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("pmcp")
    site = tmp / "site"
    site.mkdir()
    (site / "strength.md").write_text("# Strength\n\n- Data through: 2026-11-29\n\n| Exercise | Status |\n|---|---|\n| Back Squat | Rebuilding |\n")
    (site / "next.md").write_text("# Next workout: Push\n\n- Data through: 2026-11-29\n\n| Bench Press | 3×8 · 40 kg |\n")
    for y in (2024, 2025):
        (site / f"year-{y}.md").write_text(f"# Year {y}\n\n- Data through: 2025-12-24\n\n| {y}-01-03 | notebook | push |\n")
    (site / "year-draft.md").write_text("not a year")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    issuer = f"http://localhost:{port}"
    cfg = {"issuer": issuer, "password_hash": bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(4)).decode(),
           "state_dir": tmp / "state", "logbook_dir": str(site), "bind": "127.0.0.1", "port": port}
    app, provider = build(cfg)
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield issuer, provider
    srv.should_exit = True
    t.join(5)


def _pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def _login(issuer, client_id, redirect, password=PASSWORD, scope="logbook:read"):
    verifier, challenge = _pkce()
    with httpx.Client(base_url=issuer, follow_redirects=False) as c:
        r = c.get("/authorize", params={"response_type": "code", "client_id": client_id, "redirect_uri": redirect,
                                        "code_challenge": challenge, "code_challenge_method": "S256", "state": "xyz",
                                        "scope": scope, "resource": f"{issuer}/mcp"})
        assert r.status_code == 302, r.text
        login = urlparse(r.headers["location"])
        assert login.path == "/login"
        req = parse_qs(login.query)["req"][0]
        page = c.get("/login", params={"req": req})
        assert page.status_code == 200 and "Claude" in page.text and "logbook:read" in page.text
        r = c.post("/login", data={"req": req, "password": password})
        return r, verifier


def _register(issuer, redirect=CLAUDE_CALLBACK, scope=None):
    body = {"redirect_uris": [redirect], "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"], "client_name": "Claude"}
    if scope is not None:
        body["scope"] = scope
    return httpx.post(f"{issuer}/register", json=body)


@pytest.mark.parametrize("registered", [None, "logbook:read", "logbook:read offline_access"])
def test_claude_scope_request_is_accepted(server, registered):
    # Claude asks for every scope in the metadata, incl. offline_access, whatever it registered with.
    issuer, _ = server
    cid = _register(issuer, scope=registered).json()["client_id"]
    r, _ = _login(issuer, cid, CLAUDE_CALLBACK, scope="logbook:read offline_access")
    assert r.status_code == 302 and r.headers["location"].startswith(CLAUDE_CALLBACK + "?code=")


def test_redirect_allowlist():
    assert allowed_redirect(CLAUDE_CALLBACK)
    assert allowed_redirect("http://localhost:33418/callback") and allowed_redirect("http://127.0.0.1/callback")
    assert not allowed_redirect("https://evil.example/callback") and not allowed_redirect("http://localhost:1/cb")


def test_discovery(server):
    issuer, _ = server
    r = httpx.post(f"{issuer}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                   headers={"Accept": "application/json, text/event-stream"})
    assert r.status_code == 401
    assert f'resource_metadata="{issuer}/.well-known/oauth-protected-resource/mcp"' in r.headers["www-authenticate"]
    prm = httpx.get(f"{issuer}/.well-known/oauth-protected-resource/mcp").json()
    assert prm["resource"] == f"{issuer}/mcp" and prm["authorization_servers"][0] == issuer
    assert "logbook:read" in prm["scopes_supported"]
    fallback = httpx.get(f"{issuer}/.well-known/oauth-protected-resource").json()
    assert fallback["resource"] == f"{issuer}/mcp" and fallback["authorization_servers"][0] == issuer
    md = httpx.get(f"{issuer}/.well-known/oauth-authorization-server").json()
    assert md["issuer"] == issuer and "offline_access" in md["scopes_supported"]
    assert md["code_challenge_methods_supported"] == ["S256"] and md["registration_endpoint"] == f"{issuer}/register"


def test_registration_rejects_foreign_redirects(server):
    issuer, _ = server
    assert _register(issuer, "https://evil.example/callback").status_code == 400
    assert _register(issuer).status_code == 201


def test_wrong_password_gets_no_code(server):
    issuer, _ = server
    cid = _register(issuer).json()["client_id"]
    r, _ = _login(issuer, cid, CLAUDE_CALLBACK, password="nope")
    assert r.status_code == 401 and "Wrong password" in r.text and "location" not in r.headers


@pytest.mark.anyio
async def test_full_flow_tool_call_and_refresh(server):
    issuer, _ = server
    redirect = "http://localhost:51234/callback"
    cid = _register(issuer, redirect).json()["client_id"]
    r, verifier = _login(issuer, cid, redirect)
    assert r.status_code == 302
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert q["state"] == ["xyz"]
    tok = httpx.post(f"{issuer}/token", data={"grant_type": "authorization_code", "code": q["code"][0], "client_id": cid,
                                              "redirect_uri": redirect, "code_verifier": verifier}).json()
    assert tok["token_type"].lower() == "bearer" and tok["refresh_token"]
    # the code is single-use
    again = httpx.post(f"{issuer}/token", data={"grant_type": "authorization_code", "code": q["code"][0], "client_id": cid,
                                                "redirect_uri": redirect, "code_verifier": verifier})
    assert again.status_code == 400 and again.json()["error"] == "invalid_grant"

    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    async with httpx.AsyncClient(headers={"Authorization": f"Bearer {tok['access_token']}"}) as hc:
        async with streamable_http_client(f"{issuer}/mcp", http_client=hc) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                init = await session.initialize()
                assert "logbook_read_page" in (init.instructions or "")
                names = {t.name for t in (await session.list_tools()).tools}
                assert {"logbook_list_pages", "logbook_read_page", "logbook_read_year"} <= names
                assert "logbook_read_year" in init.instructions
                res = await session.call_tool("logbook_read_page", {"page": "strength"})
                assert "Rebuilding" in res.content[0].text
                nxt = await session.call_tool("logbook_read_page", {"page": "next"})
                assert not nxt.is_error and "3×8 · 40 kg" in nxt.content[0].text and "'next'" in init.instructions
                listed = await session.call_tool("logbook_list_pages", {})
                assert "- next: Next workout" in listed.content[0].text
                assert "strength:" in listed.content[0].text and "2026-11-29" in listed.content[0].text
                bad = await session.call_tool("logbook_read_page", {"page": "../../etc/passwd"})
                assert bad.is_error
                assert "years (logbook_read_year): 2024, 2025 (data through 2025-12-24)" in listed.content[0].text
                year = await session.call_tool("logbook_read_year", {"year": 2025})
                assert not year.is_error and "2025-01-03 | notebook" in year.content[0].text
                missing = await session.call_tool("logbook_read_year", {"year": 1999})
                assert missing.is_error and "2024, 2025" in missing.content[0].text
                for invalid in ("../strength", "draft", None, -2025):
                    assert (await session.call_tool("logbook_read_year", {"year": invalid})).is_error, invalid

    # refresh rotates: the new pair works, the old refresh token and old access token are dead
    new = httpx.post(f"{issuer}/token", data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
                                              "client_id": cid}).json()
    assert new["access_token"] != tok["access_token"] and new["refresh_token"] != tok["refresh_token"]
    old = httpx.post(f"{issuer}/token", data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": cid})
    assert old.status_code == 400 and old.json()["error"] == "invalid_grant"
    ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    hdr = {"Accept": "application/json, text/event-stream"}
    assert httpx.post(f"{issuer}/mcp", json=ping, headers=hdr | {"Authorization": f"Bearer {tok['access_token']}"}).status_code == 401


@pytest.fixture
def anyio_backend():
    return "asyncio"
