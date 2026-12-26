"""Exercise a bound-item checkpoint in a role-owned private scene."""

import pytest

from pwm.game.global_missions import parse_copy_events


def test_private_checkpoint_spends_only_one_explicit_item():
    """Represent an item use at a grounded scene interaction."""
    surface = {"position": [58.64, 315.02, 97.26], "radius": 0.6}
    specification = {"interaction": surface, "consume_item": {"item_id": 8603, "quantity": 1}}
    (event,) = parse_copy_events([specification], 4460)
    assert (event.consume_item.item_id, event.consume_item.quantity) == (8603, 1)
    assert event.interaction.position == tuple(surface["position"])
    with pytest.raises(ValueError):
        parse_copy_events([{"cutscene": 2, "consume_item": specification["consume_item"]}], 4460)
    with pytest.raises(ValueError):
        parse_copy_events([specification | {"recipe": {"material": 8603, "quantity": 1, "product": 8604}}], 4460)
