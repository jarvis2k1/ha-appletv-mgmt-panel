"""v0.9.2 — native TV watching ("Live TV") friendly labels.

The integration (v0.21.0) books native TV time to the synthetic bundle
`tv.native` → category `linear_tv`. The panel humanizes both to "Live TV".
"""
from __future__ import annotations

from app.routes import _BUNDLE_DISPLAY, _shorten_bundle


def test_native_tv_bundle_shortens_to_live_tv():
    assert _BUNDLE_DISPLAY["tv.native"] == "Live TV"
    assert _shorten_bundle("tv.native") == "Live TV"


def test_other_bundles_still_shorten_as_before():
    # Regression guard: the new entry doesn't disturb existing mappings.
    assert _shorten_bundle("xbox.console") == "Xbox"
    assert _shorten_bundle("com.netflix.Netflix") == "Netflix"
    assert _shorten_bundle(None) == "—"
