"""v0.12.0 — Xbox status tile arithmetic."""
from __future__ import annotations

import pytest

from app.xbox import (
    find_xbox_device,
    gaming_share,
    internet_allowed,
    is_on,
    xbox_minutes_today,
)

SECONDARY = [{
    "entity_id": "device_tracker.xboxone",
    "device_kind": "xbox_presence",
    "enforcement_switch_entity_id": "switch.xboxone_internet_access",
    "bundle_id": "xbox.console",
}]


def test_finds_xbox_by_device_kind_not_entity_id():
    """Config-driven: a differently named tracker must still be found."""
    dev = find_xbox_device([{**SECONDARY[0], "entity_id": "device_tracker.konsole"}])
    assert dev and dev["bundle_id"] == "xbox.console"


def test_no_xbox_returns_none_so_the_tile_hides():
    assert find_xbox_device([]) is None
    assert find_xbox_device(None) is None
    assert find_xbox_device([{"device_kind": "apple_tv"}]) is None


@pytest.mark.parametrize("state,expected", [
    ("home", True), ("on", True), ("HOME", True),
    ("not_home", False), ("off", False), ("unavailable", False),
    ("unknown", False), (None, False), ("", False),
])
def test_presence_states(state, expected):
    """Unknown/unavailable must read as OFF — a stale tracker should never
    claim the console is running."""
    assert is_on(state) is expected


def test_internet_switch_tristate():
    """None is distinct from False: 'unknown' must not render as 'blocked'."""
    assert internet_allowed("on") is True
    assert internet_allowed("off") is False
    assert internet_allowed("unavailable") is None
    assert internet_allowed(None) is None


def test_minutes_sums_only_the_xbox_bundle():
    events = [
        {"bundle_id": "xbox.console", "duration_minutes": 6.2},
        {"bundle_id": "tv.native", "duration_minutes": 150.2},
        {"bundle_id": "xbox.console", "duration_minutes": 3.8},
    ]
    assert xbox_minutes_today(events, "xbox.console") == 10.0


def test_minutes_includes_the_open_session():
    """duration_minutes on an open event is the running total, so a session
    in progress counts instead of showing zero until it closes."""
    events = [{"bundle_id": "xbox.console", "duration_minutes": 12.5, "open": True}]
    assert xbox_minutes_today(events, "xbox.console") == 12.5


def test_minutes_survives_malformed_rows():
    events = [
        {"bundle_id": "xbox.console", "duration_minutes": None},
        {"bundle_id": "xbox.console", "duration_minutes": "nonsense"},
        {"bundle_id": "xbox.console"},
        {"bundle_id": "xbox.console", "duration_minutes": 5},
    ]
    assert xbox_minutes_today(events, "xbox.console") == 5.0


def test_minutes_empty():
    assert xbox_minutes_today([], "xbox.console") == 0.0
    assert xbox_minutes_today(None, "xbox.console") == 0.0


def test_share_is_undefined_not_zero_when_nothing_gamed():
    """0% would read as 'the Xbox sat idle'; the truth is nobody gamed."""
    assert gaming_share(0.0, 0) is None
    assert gaming_share(0.0, None) is None


def test_share_rounds_and_clamps():
    assert gaming_share(6.2, 24.8) == 25
    assert gaming_share(24.8, 24.8) == 100
    # Re-attribution can briefly overshoot; a tile reading 112% looks broken.
    assert gaming_share(30.0, 24.8) == 100
