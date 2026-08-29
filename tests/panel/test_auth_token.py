"""v0.11.0 — the panel must authenticate with the SUPERVISOR_TOKEN.

Integration v0.22.0 dropped its home-grown `api_key` and now requires Home
Assistant's own authentication (HACS review, hacs/default#9134). This addon
declares `homeassistant_api: true`, so the Supervisor proxy injects valid HA
auth for our SUPERVISOR_TOKEN.

The pre-v0.11.0 client did `token = cfg.api_key or cfg.supervisor_token`,
preferring the integration key whenever one was set. Against an
authenticated API that is exactly backwards — HA Core rejects that key, so
every request would 401. These tests pin the corrected precedence.
"""
from __future__ import annotations

import asyncio
import inspect

from app.api_client import AppletvMgmtClient
from app.config import PanelConfig


def _cfg(**kw) -> PanelConfig:
    base = dict(
        refresh_seconds=5,
        supervisor_token="SUPERVISOR-TOKEN-XYZ",
        ha_base_url="http://supervisor/core",
        allowed_user_ids=(),
    )
    base.update(kw)
    return PanelConfig(**base)


def _headers_for(cfg) -> dict:
    client = AppletvMgmtClient(cfg)
    try:
        return dict(asyncio.run(client._get_client()).headers)
    finally:
        asyncio.run(client.aclose())


def test_integration_requests_carry_the_supervisor_token():
    headers = _headers_for(_cfg())
    assert headers.get("authorization") == "Bearer SUPERVISOR-TOKEN-XYZ"


def test_config_no_longer_carries_an_integration_api_key():
    """The option is retired; nothing can accidentally send it again."""
    assert not hasattr(_cfg(), "api_key")
    assert "api_key" not in inspect.signature(PanelConfig).parameters


def test_client_source_never_sends_an_api_key():
    """Guard the precedence bug itself: a future edit reintroducing
    `cfg.api_key or cfg.supervisor_token` would 401 against v0.22.0."""
    src = inspect.getsource(AppletvMgmtClient._get_client)
    # Strip comments — the method deliberately *documents* why api_key must
    # never be sent, and that prose is not a code path.
    code = "\n".join(
        ln.split("#", 1)[0] for ln in src.splitlines()
    )
    assert "api_key" not in code, (
        "the integration client must not reference api_key in executable code"
    )


def test_missing_supervisor_token_sends_no_auth_header():
    """Fail visibly (401 upstream) rather than silently sending 'Bearer '."""
    headers = _headers_for(_cfg(supervisor_token=""))
    assert "authorization" not in {k.lower() for k in headers}
