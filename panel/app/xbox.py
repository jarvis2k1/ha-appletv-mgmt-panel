"""v0.12.0 — Xbox status tile helpers.

Pure functions so the arithmetic is testable without HA, an integration or a
browser. The route layer does the I/O and hands the results in here.

Why a dedicated tile: the Xbox is a *secondary* device on the profile — its
usage is folded into the `gaming` category alongside anything else that
lands there, so the dashboard could show "gaming 24/30 min" with no way to
tell how much of it was the console. The tile answers two questions a parent
actually asks: is it on right now, and how much of today's gaming was it.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

# Presence trackers report home/not_home; some report on/off. Treat either
# "present" spelling as on, and anything unknown as off (fail-quiet: a stale
# tracker should not claim the console is running).
_ON_STATES = {"home", "on"}


def find_xbox_device(secondary_devices: Sequence[Mapping] | None) -> dict | None:
    """Pick the Xbox out of a profile's secondary devices, config-driven.

    Matches on `device_kind` rather than the entity id, so a differently
    named tracker still works. Returns None when the profile has no Xbox,
    which is the signal to hide the tile entirely.
    """
    for dev in secondary_devices or ():
        if str(dev.get("device_kind", "")).strip().lower().startswith("xbox"):
            return dict(dev)
    return None


def is_on(entity_state: str | None) -> bool:
    return str(entity_state or "").strip().lower() in _ON_STATES


def internet_allowed(switch_state: str | None) -> bool | None:
    """The enforcement switch is an *internet access* switch: on = allowed.

    Returns None when unknown, so the template can say "unknown" instead of
    implying the child is blocked (or free) when we simply cannot tell.
    """
    s = str(switch_state or "").strip().lower()
    if s in ("on", "off"):
        return s == "on"
    return None


def xbox_minutes_today(events: Iterable[Mapping] | None, bundle_id: str) -> float:
    """Sum today's minutes attributed to the Xbox bundle.

    Includes the currently-open event: its `duration_minutes` is already the
    running total, so a session in progress is counted rather than appearing
    as zero until it closes.
    """
    total = 0.0
    for ev in events or ():
        if ev.get("bundle_id") != bundle_id:
            continue
        try:
            total += float(ev.get("duration_minutes") or 0)
        except (TypeError, ValueError):
            continue
    return round(total, 1)


def gaming_share(xbox_min: float, gaming_used_min: float | None) -> int | None:
    """Xbox as a percentage of today's gaming category.

    None when there is no gaming time yet — a share of an empty total is not
    0%, it is undefined, and rendering "0%" would read as "the Xbox was idle"
    when actually nothing gamed at all. Clamped to 100: the console can
    briefly out-total its own category during a re-attribution tick, and a
    tile reading "112%" just looks broken.
    """
    if not gaming_used_min or gaming_used_min <= 0:
        return None
    return min(100, round(xbox_min / gaming_used_min * 100))
