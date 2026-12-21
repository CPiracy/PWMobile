"""Small authored examples accepted by the standalone game parsers."""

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
