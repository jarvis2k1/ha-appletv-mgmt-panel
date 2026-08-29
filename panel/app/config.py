"""Load addon options from /data/options.json (supplied by Supervisor)."""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from .access import normalize_allowlist

_LOGGER = logging.getLogger(__name__)

OPTIONS_PATH = Path(os.environ.get("OPTIONS_FILE", "/data/options.json"))


@dataclass(frozen=True)
class PanelConfig:
    """Runtime config — what the user set in the addon options + env vars."""

    refresh_seconds: int
    supervisor_token: str
    ha_base_url: str  # Where to reach HA Core from inside the addon
    # v0.10.0 — HA user ids permitted to open the panel. Empty = deny all
    # (fail-closed); see access.py for why this must not fall open.
    allowed_user_ids: tuple[str, ...] = ()

    @property
    def api_base(self) -> str:
        return f"{self.ha_base_url.rstrip('/')}/api/appletv_mgmt"


def load() -> PanelConfig:
    """Read options + env; return frozen config."""
    raw = {}
    if OPTIONS_PATH.exists():
        try:
            raw = json.loads(OPTIONS_PATH.read_text())
        except json.JSONDecodeError as exc:
            _LOGGER.warning("Could not parse %s: %s", OPTIONS_PATH, exc)

    supervisor_token = os.environ.get("SUPERVISOR_TOKEN", "")
    # When homeassistant_api is set, http://supervisor/core proxies to HA Core
    # with the SUPERVISOR_TOKEN as bearer.
    ha_base = os.environ.get("HA_BASE_URL", "http://supervisor/core")

    cfg = PanelConfig(
        refresh_seconds=int(raw.get("refresh_seconds") or 5),
        supervisor_token=supervisor_token,
        ha_base_url=ha_base,
        allowed_user_ids=normalize_allowlist(raw.get("allowed_user_ids")),
    )
    _LOGGER.info(
        "Loaded config: ha_base=%s refresh=%ds supervisor_token_set=%s",
        cfg.ha_base_url,
        cfg.refresh_seconds,
        bool(cfg.supervisor_token),
    )
    if cfg.allowed_user_ids:
        _LOGGER.info(
            "Access control: %d allowed HA user id(s)", len(cfg.allowed_user_ids)
        )
    else:
        _LOGGER.warning(
            "Access control: allowed_user_ids is EMPTY — the panel will deny "
            "every request (fail-closed). Add HA user ids in the addon "
            "options; the 403 page shows each caller their own id."
        )
    return cfg
