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


def test_system_market_duplicate_edit_preserves_all_source_documents(tmp_path):
    """Reject duplicate references before applying any accompanying edits.

    Args:
        tmp_path: Isolated market configuration directory.
    """
    path = tmp_path / "market.toml"
    other = tmp_path / "visibility.toml"
    visibility = "[scenario]\nrecharge_catalog = false # hidden\n"
    path.write_text(PROFILE)
    other.write_text(visibility)
    files = ConfigFiles.load([path, other])
    market = files.model.scenario.profiles.system_market
    market.categories["refine"][1] = 71012
    market.page_size = 3
    files.model.scenario.recharge_catalog = True
    with pytest.raises(ValueError, match="Duplicate item references in system market category refine"):
        files.save()
    assert path.read_text() == PROFILE
    assert other.read_text() == visibility


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda categories: categories.update(new=[71012]), id="add-category"),
        pytest.param(lambda categories: categories.pop("empty"), id="remove-category"),
        pytest.param(lambda categories: categories.clear(), id="remove-all-categories"),
        pytest.param(lambda categories: categories["refine"].append(71015), id="add-item"),
        pytest.param(lambda categories: categories["refine"].clear(), id="empty-category"),
        pytest.param(lambda categories: categories["empty"].append(71015), id="refill-empty-category"),
    ],
)
def test_system_market_structural_edits_require_a_new_document(tmp_path, change):
    """Leave models with new or removed keys and list rows for deliberate document generation.

    Args:
        tmp_path: Isolated market configuration directory.
        change: Structural update requiring a new document.
    """
    path = tmp_path / "market.toml"
    path.write_text(PROFILE)
    files = ConfigFiles.load([path])
    market = files.model.scenario.profiles.system_market
    change(market.categories)
    market.page_size = 3
    with pytest.raises(ValueError):
        files.save()
    assert path.read_text() == PROFILE
    replacement = tmp_path / "replacement.toml"
    ConfigFiles.create(replacement, files.model)
    recreated = ConfigFiles.load([replacement]).model.scenario.profiles.system_market
    assert recreated.page_size == 3 and recreated.categories == market.categories
    assert tuple(recreated.categories) == tuple(market.categories)


def test_system_market_mixed_multiline_reorder_keeps_comments_and_other_parameters(tmp_path):
    """Preserve trailing labels when the opening and closing entries share different line styles.

    Args:
        tmp_path: Isolated market configuration directory.
    """
    path = tmp_path / "market.toml"
    source = PROFILE.replace("[\n    71012, # first item", "[71012, # first item").replace(
        "71014, # third item", "71014 # third item"
    )
    path.write_text(source)
    files = ConfigFiles.load([path])
    market = files.model.scenario.profiles.system_market
    market.categories["refine"].reverse()
    files.save()
    rendered = path.read_text()
    assert "71014, # third item" in rendered
    assert "71013, # second item" in rendered
    assert "71012 # first item" in rendered
    assert "page_size = 2" in rendered and "categories.empty = [] # no goods" in rendered
    assert ConfigFiles.load([path]).model == files.model
