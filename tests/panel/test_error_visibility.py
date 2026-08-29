"""Action errors must be VISIBLE and SAFE (v0.7.1).

Adversarial review 2026-06-28: the vendored htmx 2.0.4 default
`responseHandling` ({code:'[45]..', swap:false}) never swaps 4xx/5xx
responses into the DOM, so every action-error banner the routes return
(503 upstream/network, 403 CSRF, 422 invalid input) silently did
nothing. The fix keeps the semantic status codes and adds a global
`htmx:beforeSwap` override in base.html that allows those swaps.

Coupled security fix: once the banners render, their f-string
interpolations are a reflected-XSS surface — `_action_error_fragment`
now escapes message + refresh_url centrally, and the limits handlers
escape {err}/{detail}.

These tests assert both halves:
- error responses still carry the banner HTML (and the base template
  keeps the beforeSwap override that makes them visible), and
- attacker-influenced text (form fields, path params, upstream response
  bodies) renders escaped.
"""
from __future__ import annotations

import asyncio
import gc
import warnings
from pathlib import Path
from types import SimpleNamespace

import httpx
from fastapi import FastAPI

from app.routes import build_router

PANEL_DIR = Path(__file__).resolve().parents[2] / "panel"
BASE_TEMPLATE = PANEL_DIR / "app" / "templates" / "base.html"

XSS = "<script>alert(1)</script>"


def _upstream_error(status_code: int, body: str = "") -> httpx.HTTPStatusError:
    req = httpx.Request("POST", "http://supervisor/core/api/appletv_mgmt/test")
    resp = httpx.Response(status_code, text=body, request=req)
    return httpx.HTTPStatusError(f"HTTP {status_code}", request=req, response=resp)


class FakeClient:
    """Just the AppletvMgmtClient surface the routes under test touch."""

    def __init__(self, *, error: Exception | None = None) -> None:
        self._error = error

    async def status(self, profile_id: str) -> dict:
        return {
            "id": profile_id,
            "state": "ok",
            "tv_shutdown_target": "media_player.living_room_tv",
        }

    async def grant_extension(self, profile_id: str, minutes: int) -> None:
        if self._error:
            raise self._error

    async def set_mode(self, profile_id: str, mode: str) -> None:
        if self._error:
            raise self._error

    async def patch_limits(self, profile_id: str, updates: dict) -> None:
        if self._error:
            raise self._error


def make_app(client: FakeClient) -> FastAPI:
    app = FastAPI()
    app.state.cfg = SimpleNamespace(refresh_seconds=5)
    app.state.client = client
    app.include_router(build_router())
    return app


def request(
    app: FastAPI,
    method: str,
    url: str,
    *,
    data: dict | None = None,
    client_ip: str = "127.0.0.1",  # loopback passes the CSRF ingress-IP check
) -> httpx.Response:
    async def _run() -> httpx.Response:
        transport = httpx.ASGITransport(app=app, client=(client_ip, 51234))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as c:
            return await c.request(method, url, data=data)

    return asyncio.run(_run())


# ---------- visibility ----------


def test_upstream_error_returns_visible_banner_with_retry() -> None:
    app = make_app(FakeClient(error=_upstream_error(500)))
    resp = request(
        app, "POST", "/admin/actions/extension/kid", data={"minutes": "15"}
    )
    # Semantic status code is kept (beforeSwap override makes it render)...
    assert resp.status_code == 503
    # ...and the body IS the banner fragment the user must see.
    assert 'class="action-error"' in resp.text
    assert 'role="alert"' in resp.text
    assert "upstream returned 500" in resp.text
    assert 'hx-get="/admin/fragments/state/kid"' in resp.text  # retry button


def test_csrf_rejection_banner_is_visible() -> None:
    app = make_app(FakeClient())
    resp = request(
        app,
        "POST",
        "/admin/actions/extension/kid",
        data={"minutes": "15"},
        client_ip="203.0.113.9",  # not the ingress proxy
    )
    assert resp.status_code == 403
    assert 'class="action-error"' in resp.text
    assert "CSRF" in resp.text


def test_base_template_allows_error_swaps() -> None:
    """Regression guard for the htmx:beforeSwap override in base.html.

    Without it, htmx 2.0.4 default responseHandling drops every 4xx/5xx
    response on the floor and the banners asserted above never render.
    """
    html = BASE_TEMPLATE.read_text()
    assert "htmx:beforeSwap" in html
    assert "shouldSwap = true" in html
    assert "status >= 400" in html


def test_failed_actions_do_not_abandon_coroutines() -> None:
    """Regression guard (v0.7.2): error paths must not leak un-awaited
    coroutines.

    Before the fix, `_perform_action` received the action and the
    success-fragment renderer as already-created coroutines; every error
    return abandoned them, and their garbage collection emitted
    "RuntimeWarning: coroutine ... was never awaited" (addon log spam on
    each failed action). The forced gc pass makes that emission
    deterministic here.
    """
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        # Upstream error path: success renderer must not have been created.
        app = make_app(FakeClient(error=_upstream_error(500)))
        resp = request(
            app, "POST", "/admin/actions/extension/kid", data={"minutes": "15"}
        )
        assert resp.status_code == 503
        # CSRF rejection path: neither action nor renderer may be created.
        resp = request(
            app,
            "POST",
            "/admin/actions/mode/kid",
            data={"mode": "paused"},
            client_ip="203.0.113.9",
        )
        assert resp.status_code == 403
        # FakeClient re-raises one stored exception object; its __traceback__
        # pins the handler frames (and any coroutine abandoned in them) alive
        # through app.state.client. Drop our refs so gc can finalize them
        # while we're still recording warnings.
        del app, resp
        gc.collect()
    leaked = [
        w for w in caught
        if issubclass(w.category, RuntimeWarning)
        and "was never awaited" in str(w.message)
    ]
    assert not leaked, [str(w.message) for w in leaked]


# ---------- escaping (reflected XSS) ----------


def test_invalid_mode_banner_escapes_form_input() -> None:
    app = make_app(FakeClient())
    resp = request(app, "POST", "/admin/actions/mode/kid", data={"mode": XSS})
    assert resp.status_code == 503
    assert 'class="action-error"' in resp.text
    assert "<script" not in resp.text
    assert "&lt;script&gt;" in resp.text


def test_unknown_tv_action_banner_escapes_path_param() -> None:
    app = make_app(FakeClient())
    resp = request(
        app, "POST", "/admin/actions/tv/kid/%3Cimg%20src%3Dx%20onerror%3Dalert(1)%3E"
    )
    assert resp.status_code == 503
    assert "<img" not in resp.text
    assert "&lt;img" in resp.text


def test_limits_save_failure_escapes_upstream_detail() -> None:
    app = make_app(FakeClient(error=_upstream_error(400, body=XSS)))
    resp = request(
        app, "PATCH", "/admin/limits/kid", data={"daily_budget_min": "60"}
    )
    assert resp.status_code == 400
    assert "Save failed (HTTP 400)" in resp.text
    assert "<script" not in resp.text
    assert "&lt;script&gt;" in resp.text


def test_limits_invalid_input_banner_is_visible_and_escaped() -> None:
    app = make_app(FakeClient())
    # Empty base numeric field -> ValueError("daily_budget_min is required")
    resp = request(
        app, "PATCH", "/admin/limits/kid", data={"daily_budget_min": ""}
    )
    assert resp.status_code == 422
    assert 'class="action-error"' in resp.text
    assert "Invalid input" in resp.text
