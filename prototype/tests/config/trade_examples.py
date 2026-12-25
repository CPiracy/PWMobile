"""Small authored examples accepted by the standalone game parsers."""

from copy import deepcopy

from pwm.game.global_inventory import BagItem, BagProfile

TRADE = {
    "shop": {
        "shop_id": 1,
        "scene_class": 11,
        "npc_data_id": 3,
        "radius": 4,
        "starting_balances": {"0": 1000},
        "offers": {"0": {"item_id": 9, "buy_currency": 0, "buy_price": 2, "sell_currency": 0, "sell_price": 1}},
    },
    "system_market": {"page_size": 2, "categories": {"a": [9], "empty": []}},
    "mall": {
        "starting_yuanbao": 200,
        "offers": {
            "1": {
                "item_id": 9,
                "stack": 1,
                "price": 2,
                "discount": 1,
                "sell_start": -1,
                "sell_end": -1,
                "sale_start": -1,
                "sale_end": -1,
            }
        },
    },
    "exchange": {
        "starting_glory_coins": 50,
        "offers": {"1": {"item_id": 9, "price": 2, "daily_limit": 3, "max_purchase": 1, "min_level": 1, "bound": True}},
    },
    "token_shop": {
        "version": 1,
        "start": 20260101000000,
        "end": 20261231235959,
        "min_level": 1,
        "starting_yuanbao": 10,
        "coin_price": 1,
        "coin_limit": 1,
        "token_limit": 5,
        "max_save_index": 0,
        "offer": {
            "goods_id": 7,
            "save_index": 0,
            "item_id": 9,
            "stack": 1,
            "count_limit": 2,
            "min_level": 1,
            "price": 1,
        },
    },
    "common_limit_shop": {
        "starting_silver": 1,
        "offers": {
            "2": {"shop_type": 1, "tab_type": 0, "item_id": 9, "price": 1, "limit": 1, "expires_at": -1, "min_level": 1}
        },
    },
    "limit_shop": {
        "version": 1,
        "starting_bound_ingots": 200,
        "offers": {
            "0": {
                "item_id": 9,
                "stack": 1,
                "price": 2,
                "discount": 1,
                "limit": 3,
                "starts_at": 100000,
                "expires_at": 200000,
                "show_sort": 1,
                "shop_type": 0,
            }
        },
    },
    "activeness": {
        "minimum_level": 1,
        "defeat": {"activity_id": 1, "npc_data_id": 6, "points": 1, "limit": 2},
        "reward": {"award_index": 1, "required_points": 1, "item_id": 9, "quantity": 2},
    },
    "new_server_gift": {"rewards": [{"items": [{"item_id": 9, "quantity": 1}], "silver": 10}]},
    "daily_sign_in_calendar": {"starts_at": 0, "rewards": [{"silver": 10}, {"item_id": 9, "quantity": 1}]},
    "test_recharges": {"products": {"one": 5}, "first_bonus": 1},
    "market": {
        "scene_class": 11,
        "npc_data_id": 3,
        "radius": 4,
        "seller_quotas": {"1": 10},
        "open_windows": [[0, 1440]],
        "offset_minutes": 0,
        "items": {"9": {"quota": 1, "currency": 2, "price_min": 1, "price_max": 50, "price_step": -1}},
        "slots": 2,
        "listing_tax": 0,
        "deal_tax": 0,
        "starting_balances": {"0": 500, "2": 1},
    },
    "auction": {
        "max_lots": 2,
        "base_min": 1,
        "base_max": 200,
        "buyout_min": 1,
        "buyout_max": 500,
        "fee_rate": 0,
        "max_fee": 0,
        "step_percent": 1,
        "presentation_seconds": 5,
        "items": [9],
        "starting_silver": 100,
    },
}


def mission_trade_example():
    """Provide one closed authored trade loop with four rotation variants."""
    contact = {"scene_id": 11, "npc_id": 3, "position": [1, 2, 3], "radius": 4}
    tokens = [{"item_id": key, "quantity": 1} for key in range(10, 20)]
    variants = []
    for root in (101, 111, 121, 131):
        steps = [
            {
                "mission_id": root + index,
                "logic_id": index + 10,
                "limit_id": root + index,
                "predecessor_mission_id": root + index - 1 if index else None,
                "next_mission_id": root + index + 1 if index < 9 else None,
                "giver": contact,
                "recipient": contact,
                "accept_group": 4,
                "report_group": 5,
                "option_group": 6,
                "accept_lines": [1],
                "report_lines": [2],
                "option_lines": [3],
                "debit": token,
                "grant": tokens[index + 1] if index < 9 else None,
                "payout_name": "trade",
                "experience": 1,
                "silver": 2,
                "route_status": "in_scene_unverified",
            }
            for index, token in enumerate(tokens)
        ]
        variants.append(
            {
                "root_mission_id": root,
                "start_grant": tokens[0],
                "start_cost_silver": 0,
                "steps": steps,
                "total_experience": 10,
                "total_silver": 20,
            }
        )
    return {
        "statistics_id": 1,
        "activity": {
            "source": "reviewed_activity_reference",
            "activity_id": 1,
            "activity_type": 1,
            "entry_rule_id": 1,
            "unlock_function_id": 1,
            "minimum_level": 1,
            "solo": True,
        },
        "policy": {
            "epoch_utc": "2026-01-01",
            "calendar": "world_day",
            "variant_selection": "daily_rotation",
            "max_daily_starts": 1,
            "max_active_chains": 1,
            "initial_token": "grant_on_accept",
            "token_order": "reviewed_catalog_candidates",
            "final_token": "consume",
            "start_cost_silver": 0,
            "payout": "balance_nominal",
        },
        "variants": variants,
    }


def complete_catalogues():
    """Build compatible synthetic catalogs with a paused Time Store and expired Mall.

    Returns:
        Resolved game profile options without any required quest or paid checkout.
    """
    profiles = deepcopy(
        {
            key: TRADE[key]
            for key in (
                "shop",
                "mall",
                "exchange",
                "token_shop",
                "common_limit_shop",
                "limit_shop",
                "system_market",
                "market",
            )
        }
    )
    profiles["bag"] = BagProfile(4, {item: BagItem(99, True) for item in (9, 2000, 2033)})
    profiles["currency_exchange"] = {
        "rate": 10,
        "fee": 0,
        "allow_silver_ingots": True,
        "allow_gold_ingots": True,
        "gold_coins_per_gold_ingot": 600,
        "silver_ingots_per_gold_ingot": 10,
    }
    profiles["token_shop"].update(starting_yuanbao=200, enabled=False)
    profiles["market"]["starting_balances"] = {"0": 1000, "2": 200}
    common = profiles["common_limit_shop"]
    common.update(starting_silver=1000, starting_zhenbao_coin=10)
    common["offers"]["3"] = common["offers"]["2"] | {"shop_type": 2, "currency": 20}
    limited = profiles["limit_shop"]
    limited["enabled"] = False
    for kind in (1, 3):
        limited["offers"][str(kind)] = limited["offers"]["0"] | {"shop_type": kind}
    hero = profiles["exchange"]["offers"]["1"]
    for index, item, level in ((8, 2000, 27), (102, 2033, 55)):
        profiles["exchange"]["offers"][str(index)] = hero | {"item_id": item, "min_level": level}
    profiles["mall"]["offers"]["1"].update(sell_end=20260101000000)
    return profiles
