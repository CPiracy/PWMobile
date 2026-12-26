"""Verify that authored supply lists match the selected numeric guild activity."""

from pathlib import Path

import pytest

from pwm.config.base import read_profile_document

PACK = Path(__file__).parents[2] / "config" / "acceptance" / "quest-guild-supplies.toml"


def reward_table():
    """Provide one separate set of per-item and per-threshold rewards.

    Returns:
        Example numeric records with non-canonical contribution values.
    """
    return {
        key: {"m_Type": kind, "m_PrayItemNum": count, "m_GuildContribute": key * 2, "m_Item": [-1]}
        for key, kind, count in ((1, 1, -1), (2, 1, -1), (3, 1, -1), (6, 2, 3), (7, 2, 6), (8, 2, 8))
    }


def test_guild_supplies_project_two_independent_sets_of_contributions():
    """Read both bonuses from the table and keep the client order of the eight slots."""
    from attach_guild_supplies import supply_rewards

    catalog = read_profile_document(PACK)
    rewards = supply_rewards(catalog["orders"], reward_table())
    assert [row["contribution"] for row in rewards["slots"]] == [2, 2, 2, 4, 4, 6, 6, 6]
    assert rewards["rewards"] == [
        {"delivered": 3, "contribution": 12},
        {"delivered": 6, "contribution": 14},
        {"delivered": 8, "contribution": 16},
    ]


def test_rare_supplies_fit_the_native_vendor_catalog():
    """Reject the out-of-range slot from the first mounted-world attempt."""
    from attach_guild_supplies import SupplyPack

    pack = read_profile_document(PACK)
    SupplyPack.model_validate(pack)
    pack["supplies"][0]["vendor_slot"] = 210
    with pytest.raises(ValueError):
        SupplyPack.model_validate(pack)


@pytest.mark.parametrize("mismatch", ["missing", "swapped", "short", "item"])
def test_guild_supplies_reject_incomplete_or_unsupported_rewards(mismatch):
    """Prevent incompatible catalogs from becoming a cheaper successful run."""
    from attach_guild_supplies import supply_rewards

    catalog = read_profile_document(PACK)
    rates = reward_table()
    if mismatch == "missing":
        del rates[2]
    elif mismatch == "swapped":
        catalog["orders"][0]["grade"] = 6
    elif mismatch == "short":
        catalog["orders"].pop()
    else:
        rates[8]["m_Item"] = [2301]
    with pytest.raises(ValueError):
        supply_rewards(catalog["orders"], rates)
