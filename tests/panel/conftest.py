"""Make `app.*` (panel/app) importable for the panel unit tests."""
import sys
from pathlib import Path

PANEL_DIR = Path(__file__).resolve().parents[2] / "panel"
sys.path.insert(0, str(PANEL_DIR))
