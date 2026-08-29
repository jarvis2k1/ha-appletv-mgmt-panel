"""Async HTTP client for the appletv_mgmt REST API.

Auth strategy (v0.11.0 — follows integration v0.22.0):
- Always the addon's SUPERVISOR_TOKEN (Bearer), via http://supervisor/core.

  The integration's REST API now requires Home Assistant's OWN
  authentication; its home-grown `api_key` is gone. Because this addon
  declares `homeassistant_api: true`, the Supervisor proxy injects valid
  HA auth for our token — verified against HA core's own endpoints.

  The old code preferred `cfg.api_key` over the supervisor token whenever a
  key was set. Against an authenticated API that is exactly backwards: HA
  Core does not accept the integration key, so every request would 401.
"""
from __future__ import annotations

import logging
from typing import Any

import httpx

from .config import PanelConfig

_LOGGER = logging.getLogger(__name__)


class AppletvMgmtClient:
    def __init__(self, cfg: PanelConfig) -> None:
        self.cfg = cfg
        self._client: httpx.AsyncClient | None = None
        # v0.7.0 — separate client for HA CORE API calls (states + services).
        # The main client prefers the integration api_key, which HA Core does
        # NOT accept; core calls must always carry the SUPERVISOR_TOKEN.
        self._core: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            headers = {
                "Accept": "application/json",
                # v0.6.0 — tag every request as coming from the panel so
                # the integration's _resolve_actor (spec §3.6) labels
                # audit rows accurately. The integration falls back to
                # "rest" if the header is missing or unknown.
                "X-AppleTV-Mgmt-Source": "panel",
            }
            # v0.11.0 — the SUPERVISOR_TOKEN is the only token HA Core
            # accepts for us. Never send cfg.api_key here: the integration
            # dropped its own key in v0.22.0 and HA would reject it.
            if self.cfg.supervisor_token:
                headers["Authorization"] = f"Bearer {self.cfg.supervisor_token}"
            self._client = httpx.AsyncClient(timeout=5.0, headers=headers)
        return self._client

    async def _get_core_client(self) -> httpx.AsyncClient:
        """v0.7.0 — client for HA Core's own REST API (/api/states, /api/services)
        via the supervisor proxy. Requires `homeassistant_api: true` in
        config.yaml (set) and authenticates with the SUPERVISOR_TOKEN only."""
        if self._core is None:
            headers = {"Accept": "application/json"}
            if self.cfg.supervisor_token:
                headers["Authorization"] = f"Bearer {self.cfg.supervisor_token}"
            self._core = httpx.AsyncClient(timeout=5.0, headers=headers)
        return self._core

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        if self._core is not None:
            await self._core.aclose()
            self._core = None

    # ---- read endpoints ----

    async def health(self) -> dict[str, Any]:
        return await self._get("/health")

    async def profiles(self) -> list[dict[str, Any]]:
        return await self._get("/profiles")

    async def status(self, profile_id: str) -> dict[str, Any]:
        return await self._get(f"/profiles/{profile_id}/status")

    async def groups(self, profile_id: str) -> list[dict[str, Any]]:
        return await self._get(f"/profiles/{profile_id}/groups")

    async def usage(self, profile_id: str) -> dict[str, Any]:
        return await self._get(f"/profiles/{profile_id}/usage")

    async def limits(self, profile_id: str) -> dict[str, Any]:
        return await self._get(f"/profiles/{profile_id}/limits")

    async def patch_limits(
        self, profile_id: str, updates: dict[str, Any]
    ) -> dict[str, Any]:
        # POST not PATCH: the http://supervisor/core proxy returns 405
        # for PATCH methods. The integration accepts both on this URL.
        return await self._post(f"/profiles/{profile_id}/limits", updates)

    async def events(
        self,
        profile_id: str,
        *,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> dict[str, Any]:
        """from/to are YYYY-MM-DD. Defaults to today."""
        qs = []
        if date_from:
            qs.append(f"from={date_from}")
        if date_to:
            qs.append(f"to={date_to}")
        suffix = ("?" + "&".join(qs)) if qs else ""
        return await self._get(f"/profiles/{profile_id}/events{suffix}")

    async def requests(self, profile_id: str, status: str | None = None) -> list[dict[str, Any]]:
        path = f"/profiles/{profile_id}/requests"
        if status:
            path += f"?status={status}"
        return await self._get(path)

    async def actions(
        self,
        profile_id: str,
        *,
        limit: int = 20,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> dict[str, Any]:
        """v0.5.0 — system-action audit log.

        Returns {profile_id, count, limit, actions: [...]} newest-first.
        """
        qs = [f"limit={int(limit)}"]
        if date_from:
            qs.append(f"from={date_from}")
        if date_to:
            qs.append(f"to={date_to}")
        return await self._get(f"/profiles/{profile_id}/actions?{'&'.join(qs)}")

    # ---- write endpoints ----

    async def enable_adult_mode(
        self,
        profile_id: str,
        minutes: int | None = None,
        until: str | None = None,
    ) -> dict[str, Any]:
        """Enable adult mode for either N minutes OR until ISO datetime.

        v0.6.0 — integration v0.15.0+ accepts both forms. `until` must
        be an ISO 8601 string with timezone (the panel's JS converts via
        `new Date(localStr).toISOString()` so it always has Z suffix).
        """
        body: dict[str, Any] = {}
        if minutes is not None:
            body["minutes"] = minutes
        if until is not None:
            body["until"] = until
        return await self._post(f"/profiles/{profile_id}/adult_mode", body)

    async def disable_adult_mode(self, profile_id: str) -> dict[str, Any]:
        # POST {"minutes": 0}, not DELETE: Supervisor's core proxy forwards
        # only GET and POST (see patch_limits above — same 405). Sending
        # DELETE meant "cancel adult mode" silently failed from the panel,
        # so a parent could grant an override but never revoke it early.
        # Integration v0.22.0 accepts minutes:0 as an explicit disable.
        return await self._post(f"/profiles/{profile_id}/adult_mode", {"minutes": 0})

    async def set_mode(self, profile_id: str, mode: str) -> dict[str, Any]:
        """v0.6.0 — set integration mode (enforced / monitor_only / paused).

        Goes through PATCH /limits with the new `mode` field. The
        integration emits a dedicated `mode_changed` audit row with
        actor=panel (via the X-AppleTV-Mgmt-Source header).
        """
        return await self._post(f"/profiles/{profile_id}/limits", {"mode": mode})

    async def decide_request(self, request_id: str, *, approve: bool, minutes: int | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"approve": approve}
        if minutes is not None:
            body["minutes"] = minutes
        return await self._post(f"/requests/{request_id}/decide", body)

    async def grant_extension(self, profile_id: str, minutes: int) -> dict[str, Any]:
        return await self._post(f"/profiles/{profile_id}/extension", {"minutes": minutes})

    # ---- HA Core API (v0.7.0 — TV remote card) ----

    async def get_entity_state(self, entity_id: str) -> dict[str, Any]:
        """Read one entity's state+attributes from HA Core."""
        client = await self._get_core_client()
        url = f"{self.cfg.ha_base_url.rstrip('/')}/api/states/{entity_id}"
        r = await client.get(url)
        r.raise_for_status()
        return r.json()

    async def call_service(
        self, domain: str, service: str, data: dict[str, Any]
    ) -> Any:
        """Call an HA Core service (e.g. media_player.volume_set)."""
        client = await self._get_core_client()
        url = f"{self.cfg.ha_base_url.rstrip('/')}/api/services/{domain}/{service}"
        r = await client.post(url, json=data)
        r.raise_for_status()
        return r.json()

    # ---- low-level ----

    async def _get(self, path: str) -> Any:
        client = await self._get_client()
        url = f"{self.cfg.api_base}{path}"
        r = await client.get(url)
        r.raise_for_status()
        return r.json()

    async def _post(self, path: str, body: dict[str, Any]) -> Any:
        client = await self._get_client()
        url = f"{self.cfg.api_base}{path}"
        r = await client.post(url, json=body)
        r.raise_for_status()
        return r.json()

    async def _patch(self, path: str, body: dict[str, Any]) -> Any:
        client = await self._get_client()
        url = f"{self.cfg.api_base}{path}"
        r = await client.patch(url, json=body)
        r.raise_for_status()
        return r.json()

    async def _delete(self, path: str) -> Any:
        client = await self._get_client()
        url = f"{self.cfg.api_base}{path}"
        r = await client.delete(url)
        r.raise_for_status()
        return r.json()
