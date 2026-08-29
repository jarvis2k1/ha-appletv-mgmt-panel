"""FastAPI application factory.

Wires the addon config + API client into a single app, mounts static
assets, and registers the admin router. Designed to run behind HA
ingress at base path `X-Ingress-Path`, which `routes._ctx` propagates
into templates so all links are self-referential.
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .access import (
    HEADER_USER_DISPLAY,
    HEADER_USER_ID,
    HEADER_USER_NAME,
    denial_page,
    is_allowed,
)
from .api_client import AppletvMgmtClient
from .config import load as load_config
from .routes import build_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
_LOGGER = logging.getLogger(__name__)


def create_app() -> FastAPI:
    cfg = load_config()
    client = AppletvMgmtClient(cfg)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        _LOGGER.info("Apple TV Mgmt Panel v%s starting", __version__)
        # Probe the integration so we fail loudly on auth-key mismatch
        # rather than silently 401'ing every fragment fetch (QA P1 #16).
        try:
            health = await client.health()
            _LOGGER.info(
                "Integration reachable: domain=%s version=%s auth_required=%s profiles=%s",
                health.get("domain"),
                health.get("version"),
                health.get("auth_required"),
                health.get("profile_count"),
            )
            # v0.11.0 — integration v0.22.0 always requires HA auth, which
            # the Supervisor proxy supplies for us. A missing SUPERVISOR_TOKEN
            # is now the only way this can fail.
            if not cfg.supervisor_token:
                _LOGGER.error(
                    "No SUPERVISOR_TOKEN available — every request to the "
                    "integration will 401. This addon needs "
                    "homeassistant_api: true."
                )
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning(
                "Integration health check failed at startup: %s "
                "(panel will still serve pages but may show errors until "
                "the integration is reachable)",
                err,
            )
        try:
            yield
        finally:
            await client.aclose()
            _LOGGER.info("Apple TV Mgmt Panel shutdown")

    app = FastAPI(
        title="Apple TV Mgmt Panel",
        version=__version__,
        docs_url=None,  # No public swagger in production
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    # Expose config + client to routes via app.state
    app.state.cfg = cfg
    app.state.client = client

    # v0.10.0 — per-user gate. Registered as middleware so it covers EVERY
    # path (pages, htmx fragments, POST actions and /static alike) rather
    # than relying on each route to remember to check. The addon publishes
    # no host port, so HA ingress is the only route in and these headers
    # cannot be spoofed from the LAN.
    @app.middleware("http")
    async def _enforce_allowlist(request: Request, call_next):
        user_id = request.headers.get(HEADER_USER_ID)
        if is_allowed(user_id, cfg.allowed_user_ids):
            return await call_next(request)
        _LOGGER.warning(
            "Access denied: user_id=%r name=%r path=%s",
            user_id,
            request.headers.get(HEADER_USER_NAME),
            request.url.path,
        )
        return HTMLResponse(
            denial_page(user_id, request.headers.get(HEADER_USER_DISPLAY)),
            status_code=403,
        )

    static_dir = Path(__file__).parent / "static"
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    app.include_router(build_router())

    return app
