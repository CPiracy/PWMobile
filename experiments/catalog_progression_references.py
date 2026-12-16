"""Extract item references from Global rank shop and level reward tables."""

from collections import defaultdict

from pwm.game.global_inventory import positive_item_integer

PROGRESSION_TABLES = ("MilitaryRankShop", "LevelReward", "XiuzhenLevelReward")


def progression_references(items, tables):
    """Index typed rank shop and level reward entries by catalog item ID.

    Args:
        items: Catalog keyed by item ID.
        tables: Decoded JD tables keyed by table name and row ID.

    Returns:
        References with their table, row and recorded conditions. A reward
        group's day variants remain separate entries.
    """
    references = defaultdict(list)
    for offer_id, row in sorted(tables.get("MilitaryRankShop", {}).items()):
        item = row["m_ItemId"]
        if positive_item_integer(item) and item in items:
            references[item].append({
                "kind": "MilitaryRankShop", "offer_id": offer_id,
                "profession_id": row["m_ProfessionId"], "military_rank": row["m_NeedMilitaryRank"],
                "money_type": row["m_MoneyType"], "price": row["m_MoneyCount"],
                "limit": row["m_LimitNum"], "limit_type": row["m_LimitType"], "save_index": row["m_SaveIndex"],
            })
    for table in ("LevelReward", "XiuzhenLevelReward"):
        for row_id, row in sorted(tables.get(table, {}).items()):
            condition = {"kind": table, "row_id": row_id, "reward_level": row["m_RewardLevel"]}
            if "m_ServerLevel" in row:
                condition["server_level"] = row["m_ServerLevel"]
            for slot in ("One", "Two"):
                item, amount = row[f"m_Reward{slot}"], row[f"m_Reward{slot}Num"]
                if positive_item_integer(item) and item in items and positive_item_integer(amount):
                    references[item].append({**condition, "slot": f"Reward{slot}", "quantity": amount})
            days, outputs, counts = row["m_Day"], row["m_Reward"], row["m_RewardNum"]
            if len(days) != len(outputs) or len(outputs) != len(counts):
                continue
            for day, item, amount in zip(days, outputs, counts, strict=True):
                if positive_item_integer(item) and item in items and positive_item_integer(amount):
                    references[item].append({**condition, "slot": "Reward", "day": day, "quantity": amount})
    return dict(references)
