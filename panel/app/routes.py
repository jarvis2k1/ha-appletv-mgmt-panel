"""Page + fragment + action routes.

Convention:
- `/admin` -> full page (extends base.html)
- `/admin/fragments/*` -> bare HTML for htmx swap targets
- `/admin/actions/*` -> POST handlers that mutate state, return fragments

All templates receive `base` (= `X-Ingress-Path`) so every internal
link / hx-get URL works behind ingress.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import escape

from . import __version__
from .xbox import (
    find_xbox_device,
    gaming_share,
    internet_allowed,
    is_on,
    xbox_minutes_today,
)
from .api_client import AppletvMgmtClient

_LOGGER = logging.getLogger(__name__)

_TEMPLATES_DIR = Path(__file__).parent / "templates"
_env = Environment(
    loader=FileSystemLoader(str(_TEMPLATES_DIR)),
    autoescape=select_autoescape(["html"]),
    enable_async=True,
)
_env.globals["version"] = __version__


def _ctx(request: Request, page: str, **extra: Any) -> dict[str, Any]:
    """Standard template context — adds the ingress base path."""
    return {
        "request": request,
        "base": request.headers.get("X-Ingress-Path", ""),
        "page": page,
        "version": __version__,
        **extra,
    }


async def _render(name: str, ctx: dict[str, Any]) -> HTMLResponse:
    tmpl = _env.get_template(name)
    html = await tmpl.render_async(**ctx)
    # No-store so the browser/ingress iframe never serves a stale dashboard.
    # The panel renders inside an ingress iframe; without this, a newly-added
    # profile (e.g. a second device) wouldn't appear until the user manually
    # cleared the cache — a normal HA page refresh reloads the shell but reuses
    # the cached iframe document. (Live-reported 2026-06: Xbox profile added,
    # invisible until a private window.)
    return HTMLResponse(
        html,
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


def _client(request: Request) -> AppletvMgmtClient:
    return request.app.state.client


# Field-name parser for the Limits form. Form encodes nested dicts as
# `weekday_budgets_min[sat]` or `weekday_group_budgets_min[sat][gaming]`;
# we have to round-trip them into the JSON shape the API expects.
import re as _re

_FORM_FIELD_RE = _re.compile(r"^([A-Za-z_]+)((\[[A-Za-z0-9_-]+\])*)$")
_BRACKET_RE = _re.compile(r"\[([A-Za-z0-9_-]+)\]")


def _form_to_limits_patch(form) -> dict[str, Any]:
    """Convert the bracketed Limits form into the PATCH JSON shape.

    Conventions:
    - Empty string in a numeric override field = REMOVE that override
      (drop the key from the resulting dict).
    - Empty string in a base numeric field is rejected as invalid.
    - Unknown top-level fields are ignored (the API does strict
      rejection of unknowns; the form should never include them).
    """
    NUMERIC_BASES = {
        "daily_budget_min",
        "adult_mode_duration_min",
        "grace_seconds",
        "idle_grace_minutes",
    }
    PER_DAY_NUMERIC_DICTS = {"weekday_budgets_min"}
    PER_DAY_PER_GROUP_DICTS = {"weekday_group_budgets_min"}
    PER_DAY_STRING_DICTS = {"weekday_quiet_windows"}
    STRING_BASES = {"quiet_windows"}
    NUMERIC_GROUP_DICTS = {"group_budgets"}
    # v0.14.0 — checkbox fields; a hidden "0" precedes the checkbox's "1",
    # so the LAST value wins.
    BOOL_BASES = {"single_budget"}

    out: dict[str, Any] = {}

    for raw_key, raw_value in form.multi_items():
        m = _FORM_FIELD_RE.match(raw_key)
        if not m:
            continue
        head, _ = m.group(1), m.group(2)
        brackets = _BRACKET_RE.findall(raw_key)
        val = str(raw_value).strip()

        if head in BOOL_BASES and not brackets:
            out[head] = val.lower() in ("1", "true", "on", "yes")
        elif head in NUMERIC_BASES and not brackets:
            if val == "":
                raise ValueError(f"{head} is required")
            out[head] = int(val)
        elif head in STRING_BASES and not brackets:
            out[head] = val  # may be empty -> clears quiet windows
        elif head in NUMERIC_GROUP_DICTS and len(brackets) == 1:
            # group_budgets[<group>]
            group = brackets[0]
            d = out.setdefault(head, {})
            if val == "":
                continue  # empty = remove (don't include)
            d[group] = int(val)
        elif head in PER_DAY_NUMERIC_DICTS and len(brackets) == 1:
            # weekday_budgets_min[<wd>]
            wd = brackets[0]
            d = out.setdefault(head, {})
            if val == "":
                continue  # empty = inherit from base
            d[wd] = int(val)
        elif head in PER_DAY_PER_GROUP_DICTS and len(brackets) == 2:
            # weekday_group_budgets_min[<wd>][<group>]
            wd, group = brackets
            d = out.setdefault(head, {}).setdefault(wd, {})
            if val == "":
                continue
            d[group] = int(val)
        elif head in PER_DAY_STRING_DICTS and len(brackets) == 1:
            wd = brackets[0]
            d = out.setdefault(head, {})
            d[wd] = val  # empty string is a valid "no quiet windows today"
        # else: silently ignore unknowns (defense-in-depth; the API will
        # also reject if anything bad slipped through)
    return out


def _refresh_seconds(request: Request) -> int:
    return int(request.app.state.cfg.refresh_seconds)


# Set of IPs the HA ingress proxy uses to reach us. Anything else
# attempting a POST to /admin/actions/* is rejected as a CSRF probe.
_INGRESS_PROXY_IPS = {"172.30.32.2", "127.0.0.1"}


def _enforce_origin(request: Request) -> bool | None:
    """CSRF guard for /admin/actions/*. Returns False to reject, None to accept.

    Layers:
    1. Client must be the HA Supervisor ingress proxy (or loopback for
       internal tests). Anything else is a cross-network POST and gets
       blocked outright.
    2. Origin/Referer (when present) must match the request's own host.
       Browsers always set one of these on cross-origin POSTs from
       <form> submits; an attacker page on another origin would set a
       foreign value.

    A missing Origin AND missing Referer is allowed (htmx same-origin
    POSTs from a sandboxed iframe context don't always include them).
    Added v0.3.0 (QA P1 #15).
    """
    client_host = request.client.host if request.client else None
    if client_host not in _INGRESS_PROXY_IPS:
        _LOGGER.warning(
            "Rejecting action from unexpected client %s (not ingress proxy)",
            client_host,
        )
        return False

    origin = request.headers.get("origin") or request.headers.get("referer")
    if not origin:
        return None  # OK, no cross-origin signal

    # The request URL behind ingress looks like
    # http://homeassistant.local:8123/api/hassio_ingress/<token>/...
    # We compare host:port of origin to our own request host.
    try:
        from urllib.parse import urlparse

        origin_netloc = urlparse(origin).netloc
    except Exception:  # noqa: BLE001
        return False
    if origin_netloc and origin_netloc != request.url.netloc:
        _LOGGER.warning(
            "Rejecting action: origin=%s doesn't match request host=%s",
            origin_netloc,
            request.url.netloc,
        )
        return False
    return None


def _fmt_minutes(value: float | None) -> str:
    """Render minutes as `Hh Mm` for the badges. None -> '—'."""
    if value is None:
        return "—"
    total = max(0, int(round(value)))
    h, m = divmod(total, 60)
    if h:
        return f"{h}h {m:02d}m"
    return f"{m}m"


_env.filters["fmt_minutes"] = _fmt_minutes


def _fmt_dt(value: str | None) -> str:
    if not value:
        return "—"
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    return dt.astimezone().strftime("%H:%M")


_env.filters["fmt_dt"] = _fmt_dt


def _fmt_date(value: str | date) -> str:
    if isinstance(value, str):
        try:
            value = date.fromisoformat(value)
        except ValueError:
            return value
    return value.strftime("%a %d %b")


_env.filters["fmt_date"] = _fmt_date


def _short_day(value: str | date) -> str:
    """Compact label for x-axis of day charts: 'Mon' or '12 May'.

    For dates within the current week we render just the day-of-week;
    for older dates we render '12 May' (day + abbreviated month) so the
    user can still place it without rotating their head.
    """
    if isinstance(value, str):
        try:
            value = date.fromisoformat(value)
        except ValueError:
            return value
    today = date.today()
    if 0 <= (today - value).days < 7:
        return value.strftime("%a")
    return value.strftime("%d %b")


_env.filters["short_day"] = _short_day


def _time_ago(value: str | datetime) -> str:
    """Render a timestamp as 'just now' / '5 min ago' / 'today 14:32' /
    'Tue 14:32' / '12 May 14:32' — picks the most readable form."""
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value
    else:
        dt = value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    local = dt.astimezone()
    now = datetime.now(local.tzinfo)
    delta = now - local
    secs = int(delta.total_seconds())
    if secs < 0:
        return local.strftime("%H:%M")
    if secs < 60:
        return "just now"
    if secs < 3600:
        return f"{secs // 60} min ago"
    if local.date() == now.date():
        return f"today {local.strftime('%H:%M')}"
    if delta.days < 7:
        return local.strftime("%a %H:%M")
    return local.strftime("%d %b %H:%M")


_env.filters["time_ago"] = _time_ago


# v0.9.1 — curated friendly names for the common apps + the synthetic Xbox
# bundle. Mirrors the integration's own display map (kept in sync by hand —
# the panel can't import the integration). Anything not listed falls back to
# a capitalized last path segment ("smartglass" -> "Smartglass").
_BUNDLE_DISPLAY = {
    "xbox.console": "Xbox",
    # v0.9.2 — native TV watching (integration v0.21.0). Kept in sync by hand
    # with the integration's APP_DISPLAY_NAMES.
    "tv.native": "Live TV",
    # v0.13.0 — TV on a tracked device's input with no app reported, e.g. an
    # Apple TV game (integration v0.24.0). Without this the fallback showed
    # the bare last segment, "Input".
    "tv.input": "Unreported app",
    "com.netflix.Netflix": "Netflix",
    "com.google.ios.youtube": "YouTube",
    "com.disney.disneyplus": "Disney+",
    "com.amazon.aiv.AIVApp": "Prime Video",
    "com.apple.TVPlus": "Apple TV+",
    "com.apple.TVWatchList": "Apple TV",
    "com.apple.TVMusic": "Music",
    "tv.twitch": "Twitch",
    "com.plexapp.plex": "Plex",
    "tv.plex.player": "Plex",
    "com.jellyfin.jellyfin": "Jellyfin",
    "org.jellyfin.swiftfin": "Jellyfin",
    "com.spotify.client": "Spotify",
}


def _shorten_bundle(bundle_id: str | None) -> str:
    if not bundle_id:
        return "—"
    # Integration writes "unknown" when the device is on but pyatv can't
    # report a bundle id (common for many Apple TV games — MediaRemote
    # protocol just doesn't expose them). Render it honestly rather than
    # showing the literal string. (v0.4.0)
    if bundle_id == "unknown":
        return "Apple TV (app not identified)"
    if bundle_id in _BUNDLE_DISPLAY:
        return _BUNDLE_DISPLAY[bundle_id]
    # com.apple.TVPlus -> TVPlus; com.google.ios.youtube -> Youtube
    tail = bundle_id.rsplit(".", 1)[-1]
    return tail[:1].upper() + tail[1:] if tail else bundle_id


_env.filters["shorten_bundle"] = _shorten_bundle


def _state_class(state: str | None) -> str:
    return {
        "ok": "ok",
        "warning": "warn",
        "grace": "warn",
        "enforcing": "block",
    }.get((state or "").lower(), "muted")


def _human_state(state: str | None, reason: str | None) -> str:
    s = (state or "").upper() or "UNKNOWN"
    if reason:
        return f"{s} — {reason}"
    return s


def _seconds_until(iso: str | None) -> int | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    now = datetime.now(timezone.utc)
    return max(0, int((dt - now).total_seconds()))


def _hms(seconds: int) -> str:
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m"
    return f"{m}m {s:02d}s"


def build_router() -> APIRouter:
    r = APIRouter()

    # ---------- root ----------

    @r.get("/", include_in_schema=False)
    async def root(request: Request) -> Response:
        base = request.headers.get("X-Ingress-Path", "")
        return RedirectResponse(url=f"{base}/admin")

    # ---------- dashboard page ----------

    @r.get("/admin", response_class=HTMLResponse, include_in_schema=False)
    async def dashboard(request: Request) -> HTMLResponse:
        client = _client(request)
        try:
            profiles = await client.profiles()
        except httpx.HTTPError as exc:
            return await _render(
                "pages/error.html",
                _ctx(request, "dashboard", error=str(exc)),
            )
        return await _render(
            "pages/dashboard.html",
            _ctx(
                request,
                "dashboard",
                profiles=profiles,
                refresh_seconds=_refresh_seconds(request),
            ),
        )

    # ---------- fragments (per profile) ----------

    @r.get(
        "/admin/fragments/state/{profile_id}",
        response_class=HTMLResponse,
        include_in_schema=False,
    )
    async def frag_state(request: Request, profile_id: str) -> HTMLResponse:
        client = _client(request)
        try:
            status = await client.status(profile_id)
        except httpx.HTTPError as exc:
            return HTMLResponse(
                f'<div class="badge muted">offline — {escape(exc)}</div>'
            )
        adult_until = status.get("adult_mode_until")
        adult_remaining_s = _seconds_until(adult_until)
        ctx = _ctx(
            request,
            "dashboard",
            status=status,
            state_class=_state_class(status.get("state")),
            human_state=_human_state(status.get("state"), status.get("enforce_reason")),
            adult_remaining_s=adult_remaining_s,
            adult_remaining_human=_hms(adult_remaining_s) if adult_remaining_s else None,
            refresh_seconds=_refresh_seconds(request),
        )
        return await _render("fragments/state.html", ctx)

    @r.get(
        "/admin/fragments/groups/{profile_id}",
        response_class=HTMLResponse,
        include_in_schema=False,
    )
    async def frag_groups(request: Request, profile_id: str) -> HTMLResponse:
        client = _client(request)
        try:
            status, groups = await client.status(profile_id), await client.groups(profile_id)
        except httpx.HTTPError as exc:
            return HTMLResponse(f'<div class="empty-state">offline — {escape(exc)}</div>')
        current = status.get("current_group")
        return await _render(
            "fragments/groups.html",
            _ctx(
                request,
                "dashboard",
                groups=groups,
                current_group=current,
                refresh_seconds=_refresh_seconds(request),
            ),
        )

    @r.get(
        "/admin/fragments/requests/{profile_id}",
        response_class=HTMLResponse,
        include_in_schema=False,
    )
    async def frag_requests(request: Request, profile_id: str) -> HTMLResponse:
        client = _client(request)
        try:
            pending = await client.requests(profile_id, status="pending")
        except httpx.HTTPError as exc:
            return HTMLResponse(f'<div class="empty-state">offline — {escape(exc)}</div>')
        return await _render(
            "fragments/requests.html",
            _ctx(
                request,
                "dashboard",
                pending=pending,
                profile_id=profile_id,
                refresh_seconds=_refresh_seconds(request),
            ),
        )

    @r.get(
        "/admin/fragments/actions/{profile_id}",
        response_class=HTMLResponse,
        include_in_schema=False,
    )
    async def frag_actions(request: Request, profile_id: str) -> HTMLResponse:
        """v0.5.0 — Recent system-action audit feed on the Dashboard."""
        client = _client(request)
        try:
            payload = await client.actions(profile_id, limit=10)
        except httpx.HTTPError as exc:
            return HTMLResponse(f'<div class="empty-state">offline — {escape(exc)}</div>')
        return await _render(
            "fragments/actions.html",
            _ctx(
                request,
                "dashboard",
                actions=payload.get("actions", []),
                profile_id=profile_id,
                refresh_seconds=_refresh_seconds(request),
            ),
        )

    @r.get(
        "/admin/fragments/xbox/{profile_id}",
        response_class=HTMLResponse,
        include_in_schema=False,
    )
    async def frag_xbox(request: Request, profile_id: str) -> HTMLResponse:
        """v0.12.0 — Xbox status tile.

        The console is a *secondary* device: its time is folded into the
        `gaming` category with everything else, so the dashboard could show
        "gaming 24/30 min" with no way to see how much was the Xbox. This
        answers the two questions a parent asks — is it on, and how much of
        today's gaming was it.

        Entities come from the profile's `secondary_devices`, so nothing is
        hardcoded; a profile without an Xbox renders nothing and the card
        stays hidden.
        """
        client = _client(request)
        try:
            status = await client.status(profile_id)
        except httpx.HTTPError as exc:
            return HTMLResponse(f'<div class="empty-state">offline — {escape(exc)}</div>')

        dev = find_xbox_device(status.get("secondary_devices"))
        if not dev:
            return HTMLResponse("")

        # Presence + the internet-access switch. Either can be missing or
        # unavailable; the tile degrades to "unknown" rather than guessing.
        tracker_state = switch_state = None
        if dev.get("entity_id"):
            try:
                tracker_state = (await client.get_entity_state(dev["entity_id"])).get("state")
            except httpx.HTTPError:
                pass
        if dev.get("enforcement_switch_entity_id"):
            try:
                switch_state = (
                    await client.get_entity_state(dev["enforcement_switch_entity_id"])
                ).get("state")
            except httpx.HTTPError:
                pass

        # Share of today's gaming. Both calls are best-effort — a failure
        # hides the share line, it does not break the on/off readout.
        xbox_min = 0.0
        share = None
        gaming_used = None
        try:
            payload = await client.events(profile_id)
            events = payload.get("events") if isinstance(payload, dict) else payload
            xbox_min = xbox_minutes_today(events, dev.get("bundle_id") or "xbox.console")
            for grp in await client.groups(profile_id):
                if grp.get("group") == "gaming":
                    gaming_used = grp.get("used_today_min")
                    break
            share = gaming_share(xbox_min, gaming_used)
        except httpx.HTTPError:
            pass

        return await _render(
            "fragments/xbox.html",
            _ctx(
                request,
                "dashboard",
                profile_id=profile_id,
                xbox_on=is_on(tracker_state),
                tracker_state=tracker_state,
                net_allowed=internet_allowed(switch_state),
                xbox_min=xbox_min,
                gaming_used=gaming_used,
                share=share,
            ),
        )

    @r.get(
        "/admin/fragments/tv_remote/{profile_id}",
        response_class=HTMLResponse,
        include_in_schema=False,
    )
    async def frag_tv_remote(request: Request, profile_id: str) -> HTMLResponse:
        """v0.7.0 — TV remote card (volume / channel / source / off).

        The target entity is the profile's `tv_shutdown_target` (config-
        driven, no hardcoding). Live volume/mute/source are read from HA
        Core's /api/states. When the TV is off we show a hint instead of
        controls — this Samsung (encrypted protocol) cannot be powered ON
        over the network, so only the physical remote can wake it.
        """
        client = _client(request)
        try:
            status = await client.status(profile_id)
        except httpx.HTTPError as exc:
            return HTMLResponse(f'<div class="empty-state">offline — {escape(exc)}</div>')
        tv_entity = status.get("tv_shutdown_target")
        if not tv_entity:
            return HTMLResponse(
                '<div class="empty-state">No TV configured for this profile.</div>'
            )
        try:
            tv = await client.get_entity_state(tv_entity)
        except httpx.HTTPError:
            return HTMLResponse(
                f'<div class="empty-state">TV entity <code>{escape(tv_entity)}</code> '
                "unreachable.</div>"
            )
        attrs = tv.get("attributes") or {}
        vol = attrs.get("volume_level")
        return await _render(
            "fragments/tv_remote.html",
            _ctx(
                request,
                "dashboard",
                profile_id=profile_id,
                tv_entity=tv_entity,
                tv_state=tv.get("state"),
                tv_name=attrs.get("friendly_name") or tv_entity,
                volume_pct=int(round(vol * 100)) if vol is not None else None,
                is_muted=bool(attrs.get("is_volume_muted")),
                source=attrs.get("source"),
                source_list=attrs.get("source_list") or [],
                refresh_seconds=_refresh_seconds(request),
            ),
        )

    # ---------- actions ----------
    #
    # All action handlers route through `_perform_action` so:
    # 1. Errors surface visibly to the user (banner inside the fragment)
    #    rather than silently re-rendering unchanged state. Was a P0 in
    #    the v0.10/v0.3 QA review.
    # 2. CSRF protection runs in one place (rejects non-ingress origins).

    async def _action_error_fragment(
        request: Request, message: str, refresh_url: str
    ) -> HTMLResponse:
        """A small banner the user sees IN the swap target, with a retry hint.

        Escapes message AND refresh_url here (single choke point): callers
        interpolate user-controlled values (form fields, path params, the
        X-Ingress-Path header), so pass them RAW — pre-escaping would
        double-escape.
        """
        html = (
            '<div class="action-error" role="alert">'
            f"<strong>Couldn't complete that:</strong> {escape(message)}"
            f' <button type="button" hx-get="{escape(refresh_url)}" '
            'hx-swap="outerHTML" hx-target="closest .card">Retry</button>'
            "</div>"
        )
        return HTMLResponse(html, status_code=503)

    async def _perform_action(
        request: Request,
        action_label: str,
        action: Any,
        on_success: Any,
        refresh_url: str,
    ) -> HTMLResponse:
        """`action` and `on_success` are ZERO-ARG CALLABLES returning
        awaitables, not pre-created coroutines: every error path returns
        without reaching one of them, and a coroutine created eagerly at
        the call site would be abandoned un-awaited there ("RuntimeWarning:
        coroutine ... was never awaited" in the addon log on every failed
        action).
        """
        if _enforce_origin(request) is False:
            return HTMLResponse(
                '<div class="action-error" role="alert">'
                "Request blocked: bad origin (CSRF guard)."
                "</div>",
                status_code=403,
            )
        try:
            await action()
        except httpx.HTTPStatusError as exc:
            _LOGGER.warning(
                "%s failed: HTTP %s — %s",
                action_label,
                exc.response.status_code,
                exc.response.text[:200],
            )
            return await _action_error_fragment(
                request,
                f"upstream returned {exc.response.status_code}",
                refresh_url,
            )
        except httpx.HTTPError as exc:
            _LOGGER.warning("%s failed: %s", action_label, exc)
            return await _action_error_fragment(
                request, f"network error ({exc.__class__.__name__})", refresh_url
            )
        return await on_success()

    @r.post(
        "/admin/actions/adult_mode/{profile_id}/enable",
        response_class=HTMLResponse,
        include_in_schema=False,
    )
    async def act_adult_enable(
        request: Request,
        profile_id: str,
        minutes: int | None = Form(default=None),
        until: str | None = Form(default=None),
    ) -> HTMLResponse:
        """v0.6.0 — accepts EITHER minutes OR until (per spec §3.9 / §3.2.1).

        `until` is a UTC ISO string with Z suffix (client-side JS in
        state.html converts the datetime-local picker value before POST).
        The integration's §3.2.1 validator returns 422 for past times,
        TZ-naive, or both fields provided.
        """
        client = _client(request)
        base = request.headers.get("X-Ingress-Path", "")
        if until and not minutes:
            return await _perform_action(
                request,
                f"adult_mode enable until={until}",
                lambda: client.enable_adult_mode(profile_id, until=until),
                lambda: frag_state(request, profile_id),
                f"{base}/admin/fragments/state/{profile_id}",
            )
        # Fall back to minutes (default 120 for back-compat).
        return await _perform_action(
            request,
            "adult_mode enable",
            lambda: client.enable_adult_mode(profile_id, minutes=minutes or 120),
            lambda: frag_state(request, profile_id),
            f"{base}/admin/fragments/state/{profile_id}",
        )

    @r.post(
        "/admin/actions/mode/{profile_id}",
        response_class=HTMLResponse,
        include_in_schema=False,
    )
    async def act_mode_change(
        request: Request,
        profile_id: str,
        mode: str = Form(...),
    ) -> HTMLResponse:
        """v0.6.0 — set integration mode (enforced / monitor_only / paused).

        Emits a `mode_changed` audit row on the integration side with
        actor=panel (via the X-AppleTV-Mgmt-Source header set in
        api_client._get_client). Per spec §3.9 the mode pill dropdown
        in state.html calls this on every change.
        """
        client = _client(request)
        base = request.headers.get("X-Ingress-Path", "")
        if mode not in ("enforced", "monitor_only", "paused"):
            return await _action_error_fragment(
                request,
                f"invalid mode {mode!r}",
                f"{base}/admin/fragments/state/{profile_id}",
            )
        return await _perform_action(
            request,
            f"mode → {mode}",
            lambda: client.set_mode(profile_id, mode),
            lambda: frag_state(request, profile_id),
            f"{base}/admin/fragments/state/{profile_id}",
        )

    @r.post(
        "/admin/actions/adult_mode/{profile_id}/disable",
        response_class=HTMLResponse,
        include_in_schema=False,
    )
    async def act_adult_disable(request: Request, profile_id: str) -> HTMLResponse:
        client = _client(request)
        base = request.headers.get("X-Ingress-Path", "")
        return await _perform_action(
            request,
            "adult_mode disable",
            lambda: client.disable_adult_mode(profile_id),
            lambda: frag_state(request, profile_id),
            f"{base}/admin/fragments/state/{profile_id}",
        )

    @r.post(
        "/admin/actions/requests/{profile_id}/{request_id}/approve",
        response_class=HTMLResponse,
        include_in_schema=False,
    )
    async def act_req_approve(
        request: Request,
        profile_id: str,
        request_id: str,
        minutes: int | None = Form(default=None),
    ) -> HTMLResponse:
        client = _client(request)
        base = request.headers.get("X-Ingress-Path", "")
        return await _perform_action(
            request,
            f"approve {request_id}",
            lambda: client.decide_request(request_id, approve=True, minutes=minutes),
            lambda: frag_requests(request, profile_id),
            f"{base}/admin/fragments/requests/{profile_id}",
        )

    @r.post(
        "/admin/actions/requests/{profile_id}/{request_id}/deny",
        response_class=HTMLResponse,
        include_in_schema=False,
    )
    async def act_req_deny(
        request: Request,
        profile_id: str,
        request_id: str,
    ) -> HTMLResponse:
        client = _client(request)
        base = request.headers.get("X-Ingress-Path", "")
        return await _perform_action(
            request,
            f"deny {request_id}",
            lambda: client.decide_request(request_id, approve=False),
            lambda: frag_requests(request, profile_id),
            f"{base}/admin/fragments/requests/{profile_id}",
        )

    @r.post(
        "/admin/actions/extension/{profile_id}",
        response_class=HTMLResponse,
        include_in_schema=False,
    )
    async def act_extension(
        request: Request,
        profile_id: str,
        minutes: int = Form(15),
    ) -> HTMLResponse:
        """v0.5.2 — quick +N / -N extension from the Dashboard."""
        client = _client(request)
        base = request.headers.get("X-Ingress-Path", "")
        # Clamp to integration's accepted range; let server-side reject too
        try:
            mins = max(-240, min(240, int(minutes)))
        except (TypeError, ValueError):
            mins = 0
        return await _perform_action(
            request,
            f"extension {mins:+d}m",
            lambda: client.grant_extension(profile_id, minutes=mins),
            lambda: frag_state(request, profile_id),
            f"{base}/admin/fragments/state/{profile_id}",
        )

    @r.post(
        "/admin/actions/tv/{profile_id}/{action}",
        response_class=HTMLResponse,
        include_in_schema=False,
    )
    async def act_tv(
        request: Request,
        profile_id: str,
        action: str,
        volume: int | None = Form(default=None),
        source: str | None = Form(default=None),
    ) -> HTMLResponse:
        """v0.7.0 — TV remote actions against the profile's tv_shutdown_target.

        Allowlisted actions map 1:1 to media_player services:
          volume_set (form: volume 0-100), volume_up, volume_down,
          mute_toggle (reads current state, flips it),
          channel_up / channel_down (next/previous_track — on the Samsung
          device_class:tv these are the channel keys),
          source (form: source), off (turn_off).
        No turn_on: this encrypted-protocol Samsung cannot be powered on
        over the network (no WoL) — the fragment says so instead.
        """
        client = _client(request)
        base = request.headers.get("X-Ingress-Path", "")
        refresh_url = f"{base}/admin/fragments/tv_remote/{profile_id}"

        # Resolve the target entity from the profile (config-driven).
        try:
            status = await client.status(profile_id)
        except httpx.HTTPError as exc:
            return await _action_error_fragment(
                request, f"profile lookup failed ({exc.__class__.__name__})",
                refresh_url,
            )
        tv_entity = status.get("tv_shutdown_target")
        if not tv_entity:
            return await _action_error_fragment(
                request, "no TV configured for this profile", refresh_url
            )

        service_map: dict[str, tuple[str, dict[str, Any]]] = {
            "volume_up": ("volume_up", {}),
            "volume_down": ("volume_down", {}),
            "channel_up": ("media_next_track", {}),
            "channel_down": ("media_previous_track", {}),
            "off": ("turn_off", {}),
        }
        if action == "volume_set":
            if volume is None:
                return await _action_error_fragment(
                    request, "volume missing", refresh_url
                )
            pct = max(0, min(100, int(volume)))
            svc, data = "volume_set", {"volume_level": round(pct / 100.0, 2)}
        elif action == "mute_toggle":
            try:
                tv = await client.get_entity_state(tv_entity)
                muted = bool((tv.get("attributes") or {}).get("is_volume_muted"))
            except httpx.HTTPError:
                muted = False  # unknown → assume unmuted, mute it
            svc, data = "volume_mute", {"is_volume_muted": not muted}
        elif action == "source":
            if not source:
                return await _action_error_fragment(
                    request, "source missing", refresh_url
                )
            # Validate against the TV's LIVE source_list — on some
            # media_player integrations an arbitrary source string doubles
            # as an app-launch command; only pass through known inputs.
            try:
                tv = await client.get_entity_state(tv_entity)
                valid = (tv.get("attributes") or {}).get("source_list") or []
            except httpx.HTTPError:
                valid = []
            if source not in valid:
                return await _action_error_fragment(
                    request, "unknown source", refresh_url
                )
            svc, data = "select_source", {"source": source}
        elif action in service_map:
            svc, data = service_map[action]
        else:
            # Raw on purpose — _action_error_fragment escapes centrally.
            return await _action_error_fragment(
                request, f"unknown TV action '{action}'", refresh_url
            )

        return await _perform_action(
            request,
            f"tv {action} ({tv_entity})",
            lambda: client.call_service(
                "media_player", svc, {"entity_id": tv_entity, **data}
            ),
            lambda: frag_tv_remote(request, profile_id),
            refresh_url,
        )

    # ---------- limits page ----------

    @r.get("/admin/limits", response_class=HTMLResponse, include_in_schema=False)
    async def page_limits(request: Request) -> HTMLResponse:
        client = _client(request)
        try:
            profiles = await client.profiles()
        except httpx.HTTPError as exc:
            return await _render(
                "pages/error.html", _ctx(request, "limits", error=str(exc))
            )
        # Resolve limits per profile in parallel-ish (sequential is fine for 1-2).
        rows = []
        for p in profiles:
            try:
                lims = await client.limits(p["id"])
            except httpx.HTTPError as exc:
                _LOGGER.warning("limits fetch for %s failed: %s", p["id"], exc)
                continue
            rows.append(lims)
        return await _render(
            "pages/limits.html",
            _ctx(request, "limits", profiles=rows),
        )

    @r.patch(
        "/admin/limits/{profile_id}",
        response_class=HTMLResponse,
        include_in_schema=False,
    )
    async def patch_limits(request: Request, profile_id: str) -> HTMLResponse:
        if _enforce_origin(request) is False:
            return HTMLResponse(
                '<div class="action-error" role="alert">'
                "Request blocked: bad origin (CSRF guard).</div>",
                status_code=403,
            )
        # Parse the form (htmx PATCH carries a form body by default).
        form = await request.form()
        try:
            updates = _form_to_limits_patch(form)
        except ValueError as err:
            return HTMLResponse(
                f'<div class="action-error" role="alert">Invalid input: {escape(err)}</div>',
                status_code=422,
            )
        if not updates:
            # Nothing to do; re-render the section.
            return await _render_one_profile_section(request, profile_id)
        client = _client(request)
        try:
            await client.patch_limits(profile_id, updates)
        except httpx.HTTPStatusError as exc:
            detail = exc.response.text[:300]
            _LOGGER.warning("PATCH /limits failed: %s %s", exc.response.status_code, detail)
            # detail is the raw upstream response body — escape it.
            return HTMLResponse(
                f'<div class="action-error" role="alert">'
                f"Save failed (HTTP {exc.response.status_code}): {escape(detail)}</div>",
                status_code=exc.response.status_code,
            )
        except httpx.HTTPError as exc:
            _LOGGER.warning("PATCH /limits network error: %s", exc)
            return HTMLResponse(
                f'<div class="action-error" role="alert">Network error: {escape(exc)}</div>',
                status_code=503,
            )
        return await _render_one_profile_section(request, profile_id, saved=True)

    async def _render_one_profile_section(
        request: Request, profile_id: str, *, saved: bool = False
    ) -> HTMLResponse:
        """Re-render a single <section> for the profile (htmx outerHTML swap)."""
        client = _client(request)
        try:
            lims = await client.limits(profile_id)
        except httpx.HTTPError as exc:
            return HTMLResponse(
                f'<section class="profile-section"><div class="action-error" role="alert">'
                f"Couldn't reload: {escape(exc)}</div></section>",
                status_code=503,
            )
        ctx = _ctx(request, "limits", profiles=[lims], saved=saved)
        tmpl = _env.get_template("fragments/limits_section.html")
        html = await tmpl.render_async(**ctx, p=lims)
        return HTMLResponse(html)

    # ---------- activity page ----------

    @r.get("/admin/activity", response_class=HTMLResponse, include_in_schema=False)
    async def page_activity(
        request: Request,
        date_str: str | None = Query(None, alias="date"),
        profile_id: str | None = Query(None),
    ) -> HTMLResponse:
        client = _client(request)
        try:
            profiles = await client.profiles()
        except httpx.HTTPError as exc:
            return await _render(
                "pages/error.html", _ctx(request, "activity", error=str(exc))
            )
        if not profiles:
            return await _render(
                "pages/activity.html",
                _ctx(request, "activity", profiles=[], picked_profile=None,
                     events=[], picked_date=date.today().isoformat()),
            )
        picked_profile = next(
            (p for p in profiles if p["id"] == profile_id), profiles[0]
        )
        picked_date = date_str or date.today().isoformat()
        try:
            data = await client.events(
                picked_profile["id"], date_from=picked_date, date_to=picked_date
            )
            events = data.get("events", [])
        except httpx.HTTPError as exc:
            _LOGGER.warning("events fetch failed: %s", exc)
            events = []

        # Group same-bundle adjacent events for readability + totals.
        total_seconds = 0
        for e in events:
            total_seconds += int(round(e.get("duration_minutes", 0) * 60))

        # Day navigator: prev is always available; next is hidden once we
        # reach today (can't browse the future). Parse defensively — a bad
        # `date` query param should not 500 the page.
        try:
            picked = date.fromisoformat(picked_date)
        except ValueError:
            picked = date.today()
            picked_date = picked.isoformat()
        prev_date = (picked - timedelta(days=1)).isoformat()
        next_date = (
            None if picked >= date.today() else (picked + timedelta(days=1)).isoformat()
        )

        # Day summary stats (computed from the already-loaded events list).
        longest_min = max((e.get("duration_minutes", 0) for e in events), default=0)
        first_start = events[0].get("started_at") if events else None
        # last_end is None when the last event is still open (live).
        last_end = events[-1].get("ended_at") if events else None
        last_open = bool(events and events[-1].get("open"))

        return await _render(
            "pages/activity.html",
            _ctx(
                request,
                "activity",
                profiles=profiles,
                picked_profile=picked_profile,
                picked_date=picked_date,
                events=events,
                total_minutes=round(total_seconds / 60, 1),
                prev_date=prev_date,
                next_date=next_date,
                longest_min=longest_min,
                first_start=first_start,
                last_end=last_end,
                last_open=last_open,
            ),
        )

    # ---------- analytics page ----------

    @r.get("/admin/analytics", response_class=HTMLResponse, include_in_schema=False)
    async def page_analytics(
        request: Request,
        range_str: str = Query("week", alias="range"),
        profile_id: str | None = Query(None),
    ) -> HTMLResponse:
        client = _client(request)
        try:
            profiles = await client.profiles()
        except httpx.HTTPError as exc:
            return await _render(
                "pages/error.html", _ctx(request, "analytics", error=str(exc))
            )
        if not profiles:
            return await _render(
                "pages/analytics.html",
                _ctx(request, "analytics", profiles=[], picked_profile=None),
            )
        picked_profile = next(
            (p for p in profiles if p["id"] == profile_id), profiles[0]
        )

        # Range -> day count
        days_by_range = {"week": 7, "month": 30, "quarter": 90}
        days = days_by_range.get(range_str, 7)
        today = date.today()
        date_from = today - timedelta(days=days - 1)

        # Fetch limits for budget overlay + bundle->group mapping
        try:
            limits = await client.limits(picked_profile["id"])
        except httpx.HTTPError:
            limits = {}
        daily_budget = limits.get("daily_budget_min") or 0
        group_budgets = limits.get("group_budgets_min") or {}

        try:
            data = await client.events(
                picked_profile["id"],
                date_from=date_from.isoformat(),
                date_to=today.isoformat(),
            )
            events = data.get("events", [])
        except httpx.HTTPError as exc:
            _LOGGER.warning("analytics events fetch failed: %s", exc)
            events = []

        # Build per-day totals + per-day-per-bundle + per-bundle totals.
        per_day_min: dict[str, float] = defaultdict(float)
        per_day_bundle_min: dict[str, dict[str, float]] = defaultdict(
            lambda: defaultdict(float)
        )
        per_bundle_min: dict[str, float] = defaultdict(float)

        for e in events:
            try:
                started = datetime.fromisoformat(
                    e["started_at"].replace("Z", "+00:00")
                ).astimezone()
            except (KeyError, ValueError):
                continue
            d = started.date().isoformat()
            mins = float(e.get("duration_minutes", 0) or 0)
            per_day_min[d] += mins
            bundle = e.get("bundle_id") or "unknown"
            per_day_bundle_min[d][bundle] += mins
            per_bundle_min[bundle] += mins

        # Materialize the day series in order
        day_series = []
        for i in range(days):
            d = (date_from + timedelta(days=i)).isoformat()
            day_series.append({
                "date": d,
                "minutes": round(per_day_min.get(d, 0), 1),
                "bundles": dict(per_day_bundle_min.get(d, {})),
            })

        # Top apps sorted by minutes desc, capped at 10
        top_apps = sorted(
            [{"bundle_id": b, "minutes": round(m, 1)} for b, m in per_bundle_min.items()],
            key=lambda r: r["minutes"],
            reverse=True,
        )[:10]
        max_app_minutes = max((a["minutes"] for a in top_apps), default=0)

        # Max day total (for chart scale)
        max_day_min = max([d["minutes"] for d in day_series] + [daily_budget], default=0)

        # Total + averages
        total_min = round(sum(d["minutes"] for d in day_series), 1)
        avg_min = round(total_min / days, 1) if days else 0
        days_used = sum(1 for d in day_series if d["minutes"] > 0)
        # Days that blew past the budget (only meaningful when a budget is set).
        days_over = sum(
            1 for d in day_series if daily_budget and d["minutes"] > daily_budget
        )

        return await _render(
            "pages/analytics.html",
            _ctx(
                request,
                "analytics",
                profiles=profiles,
                picked_profile=picked_profile,
                range_str=range_str,
                days=days,
                date_from=date_from.isoformat(),
                date_to=today.isoformat(),
                day_series=day_series,
                top_apps=top_apps,
                max_app_minutes=max_app_minutes,
                max_day_min=max_day_min,
                daily_budget=daily_budget,
                group_budgets=group_budgets,
                total_min=total_min,
                avg_min=avg_min,
                days_used=days_used,
                days_over=days_over,
            ),
        )

    # ---------- liveness ----------

    @r.get("/livez", include_in_schema=False)
    async def livez() -> dict[str, Any]:
        return {"status": "ok", "version": __version__}

    return r
