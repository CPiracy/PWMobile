"""Keep client recipe inputs intact when completing local crafting profiles."""

import pytest

from pwm.config.craft import complete_craft
from pwm.config.models import Craft


@pytest.fixture
def profile():
    """Return one gathering point and the material usage for one recipe."""
    return {"source": {"pos_id": 7}, "recipe": {"item_id": 6200, "material_id": 7100, "material_quantity": 5}}


def test_complete_missing_outputs(profile):
    """Fill absent outputs and keep client inputs unchanged."""
    rules = Craft.model_validate(
        {
            "gather": {"7": {"items": [{"id": 7100, "quantity": 10}]}},
            "produce": {"6200": {"items": [{"id": 6200, "quantity": 50}]}},
            "combine": {"15": {"items": [{"id": 21, "quantity": 1}]}},
        }
    )
    base = {"15": {"material": 20, "quantity": 3}}
    crafted, combined = complete_craft(rules, profile, base)
    assert crafted["source"] == {"pos_id": 7, "item_id": 7100, "quantity": 10}
    assert crafted["recipe"] == {**profile["recipe"], "quantity": 50}
    assert combined["15"] == {"material": 20, "quantity": 3, "product": 21}
    assert "quantity" not in profile["recipe"]
    assert "product" not in base["15"]


@pytest.mark.parametrize(
    "row",
    [
        {"id": 6201, "quantity": 2},
        {"id": 6200, "quantity": 5, "chance": 0.1},
    ],
)
def test_reject_ambiguous_outputs(profile, row):
    """Do not silently redirect recipes or discard probabilities."""
    rules = Craft.model_validate({"produce": {"6200": {"items": [row]}}})
    with pytest.raises(ValueError, match="craft.produce"):
        complete_craft(rules, profile, None)


def test_no_overrides(profile):
    """Even an identical output quantity must have a single owner."""
    profile["recipe"]["quantity"] = 50
    rules = Craft.model_validate({"produce": {"6200": {"items": [{"id": 6200, "quantity": 50}]}}})
    with pytest.raises(ValueError, match="quantity"):
        complete_craft(rules, profile, None)
