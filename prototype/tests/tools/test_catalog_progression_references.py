"""Check item references from rank shop and level reward entries."""

import pytest
from catalog_progression_references import progression_references


def test_rank_shop_keeps_offer_requirements():
    """Keep cost and eligibility fields for entries in the catalog."""
    row = {
        "m_ItemId": 94101,
        "m_ProfessionId": 0,
        "m_NeedMilitaryRank": 1,
        "m_MoneyType": 1,
        "m_MoneyCount": 1000,
        "m_LimitNum": 1,
        "m_LimitType": 2,
        "m_SaveIndex": 3,
    }
    tables = {"MilitaryRankShop": {1: row, 2: {**row, "m_ItemId": 94103}}}
    assert progression_references({94101: {}}, tables) == {
        94101: [
            {
                "kind": "MilitaryRankShop",
                "offer_id": 1,
                "profession_id": 0,
                "military_rank": 1,
                "money_type": 1,
                "price": 1000,
                "limit": 1,
                "limit_type": 2,
                "save_index": 3,
            }
        ]
    }


@pytest.mark.parametrize("table", ["LevelReward", "XiuzhenLevelReward"])
def test_level_rewards_keep_day_variants_separate(table):
    """Preserve distinct quantities for the same item on different day rows."""
    row = {
        "m_RewardLevel": 10,
        "m_RewardOne": 864,
        "m_RewardOneNum": 1,
        "m_RewardTwo": 2000,
        "m_RewardTwoNum": 2,
        "m_Day": [0, 30, 60],
        "m_Reward": [806, 806, 1420],
        "m_RewardNum": [2, 1, 0],
    }
    condition = {"kind": table, "row_id": 0, "reward_level": 10}
    if table == "LevelReward":
        row["m_ServerLevel"] = 5
        condition["server_level"] = 5
    result = progression_references({806: {}, 864: {}, 1420: {}}, {table: {0: row}})
    assert result == {
        806: [
            {**condition, "slot": "Reward", "day": 0, "quantity": 2},
            {**condition, "slot": "Reward", "day": 30, "quantity": 1},
        ],
        864: [{**condition, "slot": "RewardOne", "quantity": 1}],
    }
    row["m_Day"] = [0]
    assert progression_references({806: {}, 864: {}}, {table: {0: row}}) == {864: result[864]}
