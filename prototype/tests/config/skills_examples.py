"""Small authored skill and equipment catalogs for offline exercises."""

SKILLS = {
    "item_combine": {"1": {"material": 9, "quantity": 3, "product": 10}},
    "meridians": {
        "manual_id": 1,
        "manual_level": 1,
        "min_role_level": 5,
        "material_id": 9,
        "nodes": [{"slot_id": 1, "cost": 2}],
    },
    "sacred_books": {"1": {"item_id": 12, "luck_bonus": 5}},
    "craft": {
        "starting_vigor": 80,
        "min_role_level": 5,
        "gather_level": 1,
        "cooking_level": 1,
        "source": {
            "scene_class": 11,
            "pos_id": 8,
            "index": 0,
            "position": [1, 2, 3],
            "radius": 4,
            "item_id": 9,
            "quantity": 3,
            "vigor": 1,
            "skill_level": 1,
        },
        "recipe": {
            "item_id": 10,
            "quantity": 1,
            "material_id": 9,
            "material_quantity": 3,
            "vigor": 1,
            "skill_level": 1,
        },
    },
    "constellation": {"planet_id": 5, "minimum_level": 5, "slots": [{"slot_id": 1, "item_id": 9, "quantity": 2}]},
    "starplate": {"item_id": 11, "min_star_level": 3, "stars": {"1": 12}},
    "card_formations": {"role_id": 1, "guid": 23, "card_id": 5, "slots": [1]},
    "eidolon_missions": {"18446744073709551614": {"mission_id": 1, "data_id": 0}},
    "fate_charms": {
        "slots": {"0": [12]},
        "strength": 1,
        "resonance_strength": 1,
        "upgrade": {"item_id": 9, "quantity": 3, "strength": 2},
    },
    "guild_training": {
        "attribute_index": 1,
        "guild_limits": {"1": 1},
        "rank_costs": [{"contribution": 2, "silver": 3}],
    },
    "talismans": {
        "0": {
            "data_id": 2,
            "server_level": 1,
            "shard": 9,
            "quantity": 3,
            "silver": 10,
            "reward": 10,
            "yield_per_shard": 2,
        }
    },
    "artifacts": {"capacity": 3, "artifacts": {"1": {"minimum_level": 1, "quality": 1, "color": 0, "base_level": 0}}},
}
