"""v0.10.0 — per-user access control for the ingress panel.

Context: the addon used to ship `panel_admin: true`, so HA showed the panel
only to admins and the panel trusted anyone who reached it. That conflates
"may reconfigure the smart home" with "may change a child's screen time".
v0.10.0 flips to `panel_admin: false` + an explicit allow-list enforced here,
so a non-admin parent can be let in while a child with an HA account cannot.

Because the addon now relies on its OWN gate rather than HA's, these tests
are load-bearing: a fall-open regression would silently expose the panel to
every household member with a Home Assistant login.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, PlainTextResponse

from app.access import (
    HEADER_USER_DISPLAY,
    HEADER_USER_ID,
    denial_page,
    is_allowed,
    normalize_allowlist,
)

# Fabricated ids in the shape HA uses (32 hex chars). Deliberately NOT any
# real installation's — these end up in a public repository.
PARENT_A = "1111111111111111111111111111aaaa"
PARENT_B = "2222222222222222222222222222bbbb"
CHILD = "3333333333333333333333333333cccc"


# --------------------------------------------------------------------------
# Pure predicate
# --------------------------------------------------------------------------

def test_empty_allowlist_denies_everyone():
    """Fail-closed. An unconfigured deploy must NOT admit every HA user —
    that is precisely the hole `panel_admin: false` would otherwise open."""
    for uid in (PARENT_A, CHILD, PARENT_B, "", None):
        assert is_allowed(uid, ()) is False, uid


def test_missing_ingress_header_denied():
    """No identity means the request did not traverse HA ingress."""
    allowed = normalize_allowlist([PARENT_A])
    assert is_allowed(None, allowed) is False
    assert is_allowed("", allowed) is False


def test_allowed_and_denied_users():
    allowed = normalize_allowlist([PARENT_A, PARENT_B])
    assert is_allowed(PARENT_A, allowed) is True
    assert is_allowed(PARENT_B, allowed) is True
    # The child has a real HA account but must never reach the panel.
    assert is_allowed(CHILD, allowed) is False


def test_normalize_tolerates_human_input():
    """Supervisor's YAML list editor leaves blanks and stray spaces behind,
    and ids get copy/pasted with inconsistent case."""
    assert normalize_allowlist(
        ["  " + PARENT_A.upper() + " ", "", None, PARENT_A, PARENT_B]
    ) == (PARENT_A, PARENT_B)
    assert normalize_allowlist(None) == ()
    assert normalize_allowlist([]) == ()


def test_matching_is_case_insensitive():
    assert is_allowed(PARENT_A.upper(), normalize_allowlist([PARENT_A.lower()])) is True


def test_no_substring_or_prefix_match():
    """An id must match whole — never as a prefix of a longer one."""
    allowed = normalize_allowlist([PARENT_A])
    assert is_allowed(PARENT_A[:16], allowed) is False
    assert is_allowed(PARENT_A + "extra", allowed) is False


# --------------------------------------------------------------------------
# Denial page
# --------------------------------------------------------------------------

def test_denial_page_shows_caller_id_for_self_service():
    page = denial_page(PARENT_B, "Second Parent")
    assert PARENT_B in page          # admin can copy it into the addon options
    assert "Second Parent" in page
    assert "allowed_user_ids" in page


def test_denial_page_handles_absent_identity():
    page = denial_page(None, None)
    assert "did not come through Home Assistant" in page


# --------------------------------------------------------------------------
# Middleware — the gate as actually wired
# --------------------------------------------------------------------------

def _app_with_gate(allowed):
    """Mirror main.create_app()'s middleware against a trivial router, so the
    test exercises the real gate without standing up the whole panel."""
    from app.access import HEADER_USER_NAME  # noqa: F401  (parity w/ main)

    cfg = SimpleNamespace(allowed_user_ids=normalize_allowlist(allowed))
    app = FastAPI()

    @app.middleware("http")
    async def _enforce(request, call_next):
        uid = request.headers.get(HEADER_USER_ID)
        if is_allowed(uid, cfg.allowed_user_ids):
            return await call_next(request)
        return HTMLResponse(
            denial_page(uid, request.headers.get(HEADER_USER_DISPLAY)),
            status_code=403,
        )

    @app.get("/")
    async def _index():
        return PlainTextResponse("SECRET-PANEL-BODY")

    @app.post("/profiles/x/extension")
    async def _grant():
        return PlainTextResponse("GRANTED")

    return app


def _request(app, method, path, headers=None):
    async def _go():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://t"
        ) as c:
            return await c.request(method, path, headers=headers or {})

    return asyncio.run(_go())


def test_middleware_allows_listed_user():
    app = _app_with_gate([PARENT_A, PARENT_B])
    r = _request(app, "GET", "/", {HEADER_USER_ID: PARENT_B})
    assert r.status_code == 200
    assert "SECRET-PANEL-BODY" in r.text


def test_middleware_blocks_child_account():
    app = _app_with_gate([PARENT_A, PARENT_B])
    r = _request(app, "GET", "/", {HEADER_USER_ID: CHILD})
    assert r.status_code == 403
    assert "SECRET-PANEL-BODY" not in r.text
    assert "Access denied" in r.text


def test_middleware_blocks_state_changing_post():
    """A denied user must not be able to grant themselves screen time —
    the gate covers POST actions, not just page loads."""
    app = _app_with_gate([PARENT_A])
    r = _request(app, "POST", "/profiles/x/extension", {HEADER_USER_ID: CHILD})
    assert r.status_code == 403
    assert "GRANTED" not in r.text


def test_middleware_blocks_unconfigured_deploy():
    app = _app_with_gate([])
    r = _request(app, "GET", "/", {HEADER_USER_ID: PARENT_A})
    assert r.status_code == 403


def test_middleware_blocks_request_without_ingress_headers():
    app = _app_with_gate([PARENT_A])
    r = _request(app, "GET", "/")
    assert r.status_code == 403
