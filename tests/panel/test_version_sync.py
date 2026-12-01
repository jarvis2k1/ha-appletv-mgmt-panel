"""app.__version__ must match panel/config.yaml: the supervisor installs by the
config version, but the startup log and the static ?v= cache-buster read
__version__. v0.13.0 shipped with __version__ still at 0.12.0."""
from __future__ import annotations

import re
from pathlib import Path

from app import __version__


def test_app_version_matches_addon_config():
    cfg = (Path(__file__).resolve().parents[2] / "panel" / "config.yaml").read_text()
    m = re.search(r'^version:\s*"?([^"\s]+)"?', cfg, re.M)
    assert m, "no version in panel/config.yaml"
    assert __version__ == m.group(1)
