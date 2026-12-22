"""Preserve system market item labels when reordering authored categories."""

import pytest

from pwm.config.documents import ConfigFiles

PROFILE = """[scenario.profiles.system_market]
page_size = 2
categories.refine = [
    71012, # first item
    71013, # second item
    71014, # third item
]
categories.empty = [] # no goods
"""


def test_system_market_item_order_moves_labels(tmp_path):
    """Keep the comments attached to their item references across a save.

    Args:
        tmp_path: Temporary configuration directory.
    """
    path = tmp_path / "market.toml"
    path.write_text(PROFILE)
    files = ConfigFiles.load([path])
    files.model.scenario.profiles.system_market.categories["refine"].reverse()
    files.save()
    expected = PROFILE.replace("71012, # first item", "71014, # third item", 1).replace(
        "    71014, # third item\n]", "    71012, # first item\n]", 1
    )
    assert path.read_text() == expected
    assert ConfigFiles.load([path]).model == files.model


def test_system_market_mixed_edit_preserves_source_document(tmp_path):
    """Require a separate edit when moving and replacing labeled item references together.

    Args:
        tmp_path: Temporary configuration directory.
    """
    path = tmp_path / "market.toml"
    path.write_text(PROFILE)
    files = ConfigFiles.load([path])
    files.model.scenario.profiles.system_market.categories["refine"][:] = [71014, 71013, 71015]
    with pytest.raises(ValueError, match="moving and replacing refine entries"):
        files.save()
    assert path.read_text() == PROFILE


def test_system_market_category_order_change_cannot_be_silently_lost(tmp_path):
    """Reject an unsupported category move before writing any accompanying edits."""
    path = tmp_path / "market.toml"
    path.write_text(PROFILE)
    files = ConfigFiles.load([path])
    market = files.model.scenario.profiles.system_market
    market.categories = dict(reversed(list(market.categories.items())))
    market.page_size = 3
    with pytest.raises(ValueError, match="system_market category order"):
        files.save()
    assert path.read_text() == PROFILE
    restored = ConfigFiles.load([path]).model.scenario.profiles.system_market
    assert tuple(restored.categories) == ("refine", "empty")
    assert restored.page_size == 2
