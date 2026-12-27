"""Cross-check room ownership in the combined acceptance world."""

import tomllib
from pathlib import Path


def test_sworn_and_daily_party_rooms_have_independent_admission():
    """Reject ambiguous mission and party-ready handlers for a single scene."""
    root = Path(__file__).resolve().parents[2] / "config" / "acceptance"
    sworn = tomllib.loads((root / "quest-sworn-expeditions.toml").read_text(encoding="utf-8"))
    dungeons = tomllib.loads((root / "quest-daily-dungeon-clears.toml").read_text(encoding="utf-8"))
    parties = [route["class_id"] for route in dungeons["copies"]]
    expeditions = [route["scene"] for route in sworn["expedition"]]
    owners = parties + expeditions
    assert len(owners) == len(set(owners))
