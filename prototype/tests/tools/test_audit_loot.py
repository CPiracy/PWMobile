"""Verify the acquisition report against active targets and authored sources."""

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from audit_loot import report

from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_inventory import BagItem, BagProfile, parse_bag
from pwm.game.global_shop import GLORY_COIN, HONOR_COIN


class AuditLootTest(unittest.TestCase):
    def test_craft_preserves_surplus_and_requires_room_for_both_products(self):
        manifest = {
            "catalog": {"1": "Herb", "2": "Tea", "3": "Residue"},
            "available_targets": [],
            "available_gather_points": [[592, 7, 0]],
            "level": 9,
        }
        bag = {"slots": 1, "items": {key: {"bound": False, "max_stack": 10} for key in manifest["catalog"]}}
        craft = {
            "starting_vigor": 20,
            "min_role_level": 9,
            "gather_level": 1,
            "cooking_level": 2,
            "source": {
                "scene_class": 592,
                "pos_id": 7,
                "index": 0,
                "position": [1, 0, 0],
                "radius": 2,
                "item_id": 1,
                "quantity": 2,
                "vigor": 4,
                "skill_level": 1,
            },
            "recipe": {
                "item_id": 2,
                "quantity": 1,
                "material_id": 1,
                "material_quantity": 1,
                "vigor": 3,
                "skill_level": 2,
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"

            def missing():
                report({"targets": []}, manifest, output, bag=bag, craft=craft)
                return [
                    row["item_id"]
                    for row in json.loads(output.read_text(encoding="utf-8"))
                    if row["status"] == "missing"
                ]

            self.assertEqual(missing(), [2, 3])
            craft["recipe"]["material_quantity"] = 2
            self.assertEqual(missing(), [3])
            craft["recipe"]["byproduct"] = {"item_id": 3, "quantity": 1, "chance": 1}
            self.assertEqual(missing(), [2, 3])
            craft["recipe"]["byproduct"]["chance"] = 0.5
            self.assertEqual(missing(), [3])
            bag["slots"] = 2
            self.assertEqual(missing(), [])

    def test_walk_route_must_reach_the_gather_point_before_crafting(self):
        scene = Scene(592, (0, 0, 0), npcs=(SceneNpc(6001, 6191, (5, 0, 0), 1, 2),))
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": 41, "min_level": 1, "damage": 1, "radius": 2, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": 592, "server_id": 6001, "hp": 1}],
        }
        manifest = {
            "catalog": {"1": "Herb", "2": "Tea"},
            "profession": 1,
            "level": 9,
            "available_gather_points": [[592, 7, 0]],
        }
        bag = BagProfile(1, {1: BagItem(10, False), 2: BagItem(10, False)})
        craft = {
            "starting_vigor": 20,
            "min_role_level": 9,
            "gather_level": 1,
            "cooking_level": 2,
            "source": {
                "scene_class": 592,
                "pos_id": 7,
                "index": 0,
                "position": [3, 0, 0],
                "radius": 2,
                "item_id": 1,
                "quantity": 1,
                "vigor": 4,
                "skill_level": 1,
            },
            "recipe": {
                "item_id": 2,
                "quantity": 1,
                "material_id": 1,
                "material_quantity": 1,
                "vigor": 3,
                "skill_level": 2,
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            for x, expected in ((0.99, "missing"), (1, "reachable")):
                manifest["walk_routes"] = [[[x, 0, 0]]]
                report(combat, manifest, output, start_scene=scene, bag=bag, craft=craft)
                self.assertEqual([r["status"] for r in json.loads(output.read_text())], [expected, expected])

    def test_external_catalog_detects_unreviewed_items_without_inventing_sources(self):
        manifest = {
            "catalog": {"11": "Ore", "12": "Ring"},
            "available_targets": [],
            "sources": [{"item_id": 11, "name": "Mine"}],
            "excluded": {"12": "Retired"},
        }
        with tempfile.TemporaryDirectory() as directory:
            table = Path(directory) / "CommonItem_JD.txt"
            output = Path(directory) / "report.json"
            header = "Id\tName\tClassID\tSubClassID\nINT\tSTRING\tINT\tINT\n#ID\n"
            content = header + "12\tOld ring\t1\t2\n11\tOre\t7\t4\n"

            def check(data):
                table.write_text(data, encoding="utf-8-sig")
                return report({"targets": []}, manifest, output, common_items=table)

            self.assertEqual(check(content), 0)
            self.assertEqual(check(content + "13\t\t7\t1\n"), 1)
            rows = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(
                [(r["item_id"], r["status"], r["class_id"], r["subclass_id"]) for r in rows],
                [(11, "reachable", 7, 4), (12, "excluded", 1, 2), (13, "unreviewed", 7, 1)],
            )
            self.assertEqual(rows[0]["reason"], "Mine")
            self.assertEqual(rows[1]["reason"], "Retired")
            manifest["excluded"]["13"] = " "
            self.assertEqual(check(content + "13\t\t7\t1\n"), 1)
            manifest["excluded"]["13"] = "Technical marker"
            self.assertEqual(check(content + "13\t\t7\t1\n"), 0)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8"))[2]["reason"], "Technical marker")
            with self.assertRaisesRegex(ValueError, "13"):
                check(content)
            manifest["excluded"].pop("13")
            for invalid in [content + "11\tDuplicate\t1\t1\n", header, content + "x\tBad\t1\t2\n"]:
                with self.subTest(data=invalid), self.assertRaises(ValueError):
                    check(invalid)

    def test_combine_needs_repeatable_material_and_space_after_consumption(self):
        manifest = {"catalog": {"2003": "Stone", "2033": "Stone II"}, "available_targets": [[592, 9]]}
        target = {
            "scene_class": 592,
            "server_id": 9,
            "shared_respawn_ms": 2000,
            "victory_drop_pool": {"entries": [{"item_id": 2003, "quantity": 4, "weight": 1}]},
        }
        recipes = {"7": {"material": 2003, "quantity": 6, "product": 2033}}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"

            def check(slots, expected):
                bag = BagProfile(slots, {2003: BagItem(10, True, pickup_bound=True), 2033: BagItem(10, True)})
                result = report({"targets": [target]}, manifest, output, bag=bag, item_combine=recipes)
                row = json.loads(output.read_text(encoding="utf-8"))[1]
                self.assertEqual((result, row["status"]), (0, "reachable") if expected else (1, "missing"))
                if expected:
                    self.assertIn("Combine 7", row["reason"])
                    self.assertIn("592/9", row["reason"])

            check(1, False)
            check(2, True)
            target["victory_drop_pool"]["entries"][0]["quantity"] = 3
            check(1, True)
            manifest["available_targets"] = []
            check(2, False)
            manifest["available_targets"] = [[592, 9]]
            target["shared_respawn_ms"] = 0
            check(2, False)
            del target["shared_respawn_ms"]
            check(2, False)

    def test_combine_chain_replays_every_cycle_without_using_a_closed_loop_as_supply(self):
        manifest = {
            "catalog": {str(item): str(item) for item in (2003, 2033, 2034, 2038)},
            "available_targets": [[592, 9]],
        }
        target = {
            "scene_class": 592,
            "server_id": 9,
            "shared_respawn_ms": 2000,
            "victory_drop": {"item_id": 2003, "quantity": 1},
        }
        recipes = {
            str(key): {"material": material, "quantity": amount, "product": product}
            for key, material, amount, product in [
                (10, 2038, 1, 2003),
                (9, 2034, 2, 2038),
                (8, 2033, 5, 2034),
                (7, 2003, 6, 2033),
            ]
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"

            def check(slots):
                bag = BagProfile(slots, {int(k): BagItem(99, True, pickup_bound=True) for k in manifest["catalog"]})
                report({"targets": [target]}, manifest, output, bag=bag, item_combine=recipes)
                return json.loads(output.read_text(encoding="utf-8"))

            self.assertEqual([r["status"] for r in check(1)], ["reachable", "reachable", "missing", "missing"])
            rows = check(2)
            self.assertEqual([r["status"] for r in rows], ["reachable"] * 4)
            self.assertIn("60 pickups", rows[-1]["reason"])
            self.assertIn("Combine 7 x10 -> Combine 8 x2 -> Combine 9 x1", rows[-1]["reason"])
            manifest["available_targets"] = []
            self.assertEqual([r["status"] for r in check(2)], ["missing"] * 4)

    def test_staged_combine_reserves_intermediate_stacks_and_counts_all_pickups(self):
        manifest = {"catalog": {"1": "Dust", "2": "Bar", "3": "Stone"}, "available_targets": [[592, 9]]}
        target = {
            "scene_class": 592,
            "server_id": 9,
            "shared_respawn_ms": 2000,
            "victory_drop": {"item_id": 1, "quantity": 1},
        }
        recipes = {"7": {"material": 1, "quantity": 4, "product": 2}, "8": {"material": 2, "quantity": 5, "product": 3}}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            for slots, pickup, reachable in ((3, 1, True), (2, 1, False), (3, 2, True), (3, 3, False)):
                with self.subTest(slots=slots, pickup=pickup):
                    bag = BagProfile(
                        slots, {1: BagItem(4, False, pickup_bound=True), 2: BagItem(2, False), 3: BagItem(1, False)}
                    )
                    target["victory_drop"]["quantity"] = pickup
                    report({"targets": [target]}, manifest, output, bag=bag, item_combine=recipes)
                    row = json.loads(output.read_text(encoding="utf-8"))[-1]
                    self.assertEqual(row["status"], "reachable" if reachable else "missing")
                    if reachable:
                        self.assertIn(f"{20 // pickup} pickups", row["reason"])
                        self.assertIn("staged", row["reason"])
                        self.assertIn("Combine 7 x5 -> Combine 8 x1", row["reason"])

    def test_long_staged_recipe_never_materializes_the_total_cost(self):
        manifest = {"catalog": {str(i): str(i) for i in range(1, 21)}, "available_targets": [[592, 9]]}
        target = {
            "scene_class": 592,
            "server_id": 9,
            "shared_respawn_ms": 2000,
            "victory_drop": {"item_id": 1, "quantity": 1},
        }
        recipes = {str(i): {"material": i, "quantity": 4, "product": i + 1} for i in range(1, 20)}
        bag = BagProfile(19, {i: BagItem(4, False, pickup_bound=False) for i in range(1, 21)})
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            self.assertEqual(report({"targets": [target]}, manifest, output, bag=bag, item_combine=recipes), 0)
            row = json.loads(output.read_text(encoding="utf-8"))[-1]
            self.assertIn(f"{4**19} pickups", row["reason"])
            self.assertIn(f"staged: Combine 1 x{4**18}", row["reason"])

    def test_only_active_targets_unlock_recipe_inputs(self):
        manifest = {
            "catalog": {"1": "Ore", "2": "Bar", "3": "Stone", "4": "Marker"},
            "excluded": {"4": "Internal"},
            "sources": [{"item_id": 2, "name": "Forge", "requires": [1]}],
            "available_targets": [[592, 6667]],
        }
        combat = {
            "targets": [
                {"scene_class": 592, "server_id": 6667, "victory_drop_pool_id": 22000},
                {"scene_class": 592, "server_id": 6671, "victory_drop": {"item_id": 3, "quantity": 1}},
            ],
            "victory_drop_pools": {"22000": {"entries": [{"item_id": 1, "weight": 1, "quantity": 1}]}},
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            self.assertEqual(report(combat, manifest, output), 1)
            rows = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual([row["status"] for row in rows], ["reachable", "reachable", "missing", "excluded"])
            self.assertIn("22000", rows[1]["reason"])
            self.assertIn("6671", rows[2]["reason"])
            manifest["available_targets"].append([592, 6671])
            self.assertEqual(report(combat, manifest, output), 0)
            manifest["catalog"].pop("1")
            with self.assertRaisesRegex(ValueError, "1"):
                report(combat, manifest, output)

    def test_vendor_uses_only_received_silver_and_free_space_from_the_same_visit_path(self):
        manifest = {
            "catalog": {"1": "Gift", "2": "Ore", "3": "Herb"},
            "available_targets": [],
            "available_shops": [91],
            "level": 1,
            "profession": 1,
        }
        offer = {"item_id": 2, "buy_currency": 0, "buy_price": 7, "sell_currency": 0, "sell_price": 1, "daily_limit": 1}
        shop = {
            "shop_id": 91,
            "scene_class": 41,
            "npc_data_id": 612,
            "radius": 2,
            "starting_balances": {"0": 3},
            "offers": {"62": offer, "63": offer | {"item_id": 3}},
        }
        calendar = {"starts_at": 86400, "rewards": [{"silver": 2}, {"silver": 2}]}
        gift = {"rewards": [{"items": [{"item_id": 1, "quantity": 1}], "silver": 4}]}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            for slots, visits, expected in (
                (1, [86400], None),
                (2, [86400], "Gift 1"),
                (1, [86400, 86401], None),
                (1, [86400, 172800], "Sign-in day 2"),
            ):
                with self.subTest(slots=slots, visits=visits):
                    bag = BagProfile(slots, {key: BagItem(1, True) for key in (1, 2, 3)})
                    code = report(
                        {"targets": []},
                        manifest | {"visit_times": visits},
                        output,
                        bag=bag,
                        shop=shop,
                        daily_sign_in=calendar,
                        new_server_gift=gift,
                    )
                    self.assertEqual(code, int(expected is None))
                    for row in json.loads(output.read_text())[1:]:
                        self.assertEqual(row["status"], "reachable" if expected else "missing")
                        if expected:
                            self.assertIn(expected, row["reason"])
                            self.assertIn("Shop 91", row["reason"])

    def test_gold_vouchers_require_the_correct_currency_level_and_number_of_claims(self):
        manifest = {
            "catalog": {"511": "Voucher", "7": "Goods"},
            "available_targets": [],
            "available_shops": [91],
            "level": 9,
        }
        shop = {
            "shop_id": 91,
            "scene_class": 41,
            "npc_data_id": 612,
            "radius": 2,
            "starting_balances": {"0": 5000, "1": 1500},
            "offers": {"62": {"item_id": 7, "buy_currency": 1, "buy_price": 3500, "sell_currency": 0, "sell_price": 1}},
        }
        calendar = {"starts_at": 86400, "rewards": [{"item_id": 511, "quantity": 1}] * 2}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            for currency, level, visits, expected in ((1, 9, 2, 0), (0, 9, 2, 1), (1, 10, 2, 1), (1, 9, 1, 1)):
                with self.subTest(currency=currency, level=level, visits=visits):
                    bag = BagProfile(
                        1,
                        {511: BagItem(10, True, min_level=level, wallet_credit=(currency, 1000)), 7: BagItem(1, True)},
                    )
                    code = report(
                        {"targets": []},
                        manifest | {"visit_times": [86400, 172800][:visits]},
                        output,
                        bag=bag,
                        shop=shop,
                        daily_sign_in=calendar,
                    )
                    self.assertEqual(code, expected)
                    if not expected:
                        self.assertIn("2 x 511", json.loads(output.read_text())[0]["reason"])

    def test_listed_shop_requires_reaching_the_vendor_in_the_start_scene(self):
        scene = Scene(41, (0, 0, 0), npcs=(SceneNpc(6001, 612, (3, 0, 0), 1, 2),))
        combat = {"targets": []}
        manifest = {"catalog": {"4": "Ore"}, "profession": 1, "available_shops": [91]}
        bag = BagProfile(1, {4: BagItem(1, True)})
        shop = {
            "shop_id": 91,
            "scene_class": 41,
            "npc_data_id": 612,
            "radius": 2,
            "starting_balances": {"0": 7},
            "offers": {"62": {"item_id": 4, "buy_currency": 0, "buy_price": 7, "sell_currency": 0, "sell_price": 1}},
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"

            def check():
                return report(combat, manifest, output, start_scene=scene, bag=bag, shop=shop)

            self.assertEqual(check(), 1)
            self.assertIn("out of reach", json.loads(output.read_text())[0]["reason"])
            manifest["walk_routes"] = [[[1, 0, 0]]]
            self.assertEqual(check(), 0)
            with patch.object(Scene, "accepts_move", return_value=False):
                self.assertEqual(check(), 1)
            shop["scene_class"] = 42
            self.assertEqual(check(), 1)
            shop["scene_class"] = 41
            shop["npc_data_id"] = 613
            self.assertEqual(check(), 1)

    def test_tellus_shop_accepts_silver_from_one_reachable_mission_history(self):
        scene = Scene(592, (0, 0, 0), npcs=(SceneNpc(2006627, 22505, (8, 0, 0), 50, 1),))
        ale = {"data_id": 22501, "position": [2, 0, 0], "radius": 1}
        quests = [
            {
                "scene_class": 592,
                "mission_id": mission,
                "prerequisite_id": previous,
                "npc": None if mission == 110 else ale,
                "turn_in_npc": ale,
                "start_professions": [9] if mission == 110 else [],
                "action": {"position": [2, 0, 0], "radius": 1},
                "silver": silver,
                "items": [{"item_id": 20136, "quantity": 1}] if mission == 5604 else [],
            }
            for mission, previous, silver in (
                (110, None, 50),
                (5602, 110, 103),
                (5603, 5602, 69),
                (5604, 5603, 134),
                (777, None, 100),
            )
        ]
        offers = {
            "0": {
                "item_id": 96568,
                "buy_currency": 0,
                "buy_price": 50,
                "sell_currency": 0,
                "sell_price": 0,
                "profession": 9,
            }
        }
        catalogs = {
            "1": {
                "60": {
                    "item_id": 6200,
                    "buy_currency": 0,
                    "buy_price": 240,
                    "sell_currency": 0,
                    "sell_price": 0,
                    "min_level": 1,
                }
            }
        }
        shop = {
            "shop_id": 8,
            "scene_class": 592,
            "npc_data_id": 22505,
            "radius": 5,
            "starting_balances": {"0": 0, "1": 0},
            "offers": offers,
            "catalogs": catalogs,
        }
        manifest = {
            "catalog": {"20136": "Gale: Amber", "96568": "River Journey", "6200": "Grass Dew"},
            "available_missions": [110, 5602, 5603, 5604],
            "available_shops": [1, 8],
            "profession": 9,
            "level": 3,
            "walk_routes": [[[2, 0, 0], [4, 0, 0]]],
        }
        cases = (
            ({}, {}, 2, {20136, 96568, 6200}),
            ({"available_missions": [110, 5602, 5603]}, {}, 2, {96568}),
            ({"available_missions": [110, 5603, 5604]}, {}, 2, {96568}),
            ({"walk_routes": [[[2, 0, 0]]]}, {}, 2, {20136}),
            ({"profession": 10}, {}, 2, set()),
            ({}, {"buy_price": 357}, 2, {20136, 96568}),
            ({"available_missions": [110, 5602, 5603, 5604, 777]}, {"buy_price": 357}, 2, {20136, 96568}),
            ({}, {"buy_currency": 1}, 2, {20136, 96568}),
            ({}, {"min_level": 4}, 2, {20136, 96568}),
            ({}, {}, 1, {20136, 96568}),
        )
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            for changes, offer_changes, slots, expected in cases:
                with self.subTest(changes=changes, offer=offer_changes, slots=slots):
                    bag = BagProfile(slots, {item: BagItem(1, True) for item in (20136, 96568, 6200)})
                    profile = shop | {"catalogs": {"1": {"60": catalogs["1"]["60"] | offer_changes}}}
                    report(
                        {"targets": []},
                        manifest | changes,
                        output,
                        start_scene=scene,
                        bag=bag,
                        missions=quests,
                        shop=profile,
                    )
                    rows = {row["item_id"]: row for row in json.loads(output.read_text(encoding="utf-8"))}
                    self.assertEqual({item for item, row in rows.items() if row["status"] == "reachable"}, expected)
                    if 6200 in expected:
                        self.assertIn("110 -> 5602 -> 5603 -> 5604 -> Shop 1/60", rows[6200]["reason"])

    def test_full_bag_catalog_checks_mission_box_and_affordable_npc_offers(self):
        manifest = {
            "catalog": {"1": "Box", "2": "Silver", "3": "Stone", "4": "Ore"},
            "available_targets": [],
            "available_missions": [701],
            "available_shops": [91],
        }
        bag = {
            "slots": 4,
            "items": {key: {"bound": True, "max_stack": 1} for key in manifest["catalog"]},
            "reward_box": {"item_id": 1, "choices": [2, 3]},
        }
        quest = {
            "scene_class": 41,
            "mission_id": 701,
            "npc": {"data_id": 602, "position": [0, 0, 0], "radius": 1},
            "action": {"position": [3, 0, 0], "radius": 0.5},
            "items": [{"item_id": 1, "quantity": 1}],
        }
        shop = {
            "shop_id": 91,
            "scene_class": 41,
            "npc_data_id": 612,
            "radius": 2,
            "starting_balances": {"0": 7},
            "offers": {"62": {"item_id": 4, "buy_currency": 0, "buy_price": 7, "sell_currency": 0, "sell_price": 1}},
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"

            def check():
                return report({"targets": []}, manifest, output, bag=bag, missions=quest, shop=shop)

            self.assertEqual(check(), 0)
            rows = json.loads(output.read_text(encoding="utf-8"))
            self.assertIn("701", rows[1]["reason"])
            self.assertIn("91", rows[3]["reason"])
            shop["starting_balances"]["0"] = 6
            manifest["available_missions"] = []
            self.assertEqual(check(), 1)
            self.assertEqual([row["status"] for row in json.loads(output.read_text(encoding="utf-8"))], ["missing"] * 4)
            bag["items"]["5"] = {"bound": False, "max_stack": 3}
            with self.assertRaisesRegex(ValueError, "5"):
                check()

    def test_mission_must_fit_the_whole_reward_before_unlocking_follow_up(self):
        quests = [
            {
                "scene_class": 11,
                "mission_id": 101,
                "npc": None,
                "start_professions": [4],
                "turn_in_on_interaction": True,
                "action": {"position": [1, 0, 0], "radius": 2, "requires_interaction": True},
                "items": [{"item_id": 1, "quantity": 3}, {"item_id": 1, "quantity": 2}, {"item_id": 2, "quantity": 1}],
            },
            {
                "scene_class": 11,
                "mission_id": 102,
                "npc": None,
                "prerequisite_id": 101,
                "client_accept": {"logic_id": 865, "min_level": 10, "profession": 4},
                "turn_in_on_interaction": True,
                "action": {"position": [2, 0, 0], "radius": 2, "requires_interaction": True},
                "items": [{"item_id": 3, "quantity": 1}],
            },
        ]
        manifest = {
            "catalog": {"1": "Ore", "2": "Stone", "3": "Medal"},
            "level": 10,
            "profession": 4,
            "available_targets": [],
            "available_missions": [101, 102],
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            for slots, limit, fits in [(1, 5, False), (2, 5, True), (2, 4, False), (3, 4, True)]:
                with self.subTest(slots=slots, limit=limit):
                    bag = BagProfile(slots, {k: BagItem(limit, True) for k in (1, 2, 3)})
                    code = report({"targets": []}, manifest, output, missions=quests, bag=bag)
                    self.assertEqual(code, int(not fits))
                    rows = json.loads(output.read_text())
                    self.assertEqual([r["status"] for r in rows], ["reachable" if fits else "missing"] * 3)
                    if not fits:
                        self.assertIn("requires", rows[0]["reason"])

    def test_available_mission_still_requires_profession_level_and_prior_turn_in(self):
        quests = [
            {
                "scene_class": 11,
                "mission_id": 101,
                "npc": None,
                "start_professions": [4],
                "turn_in_on_interaction": True,
                "action": {"position": [1, 0, 0], "radius": 2, "requires_interaction": True},
                "items": [{"item_id": 1, "quantity": 1}],
            },
            {
                "scene_class": 11,
                "mission_id": 102,
                "npc": None,
                "prerequisite_id": 101,
                "client_accept": {"logic_id": 865, "min_level": 10, "profession": 4},
                "turn_in_on_interaction": True,
                "action": {"position": [2, 0, 0], "radius": 2, "requires_interaction": True},
                "items": [{"item_id": 2, "quantity": 1}],
            },
            {
                "scene_class": 11,
                "mission_id": 103,
                "npc": {"data_id": 12, "position": [1, 0, 0], "radius": 1},
                "action": {"complete_on_accept": True},
                "items": [{"item_id": 3, "quantity": 1}],
            },
        ]
        manifest = {
            "catalog": {"1": "Start", "2": "Interaction", "3": "Follow-up"},
            "available_targets": [],
            "available_missions": [101, 102, 103],
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            for profession, level, allowed in ((None, 10, []), (1, 10, []), (4, 9, [1]), (4, 10, [1, 2, 3])):
                with self.subTest(profession=profession, level=level):
                    profile = manifest | {"profession": profession, "level": level}
                    code = report({"targets": []}, profile, output, missions=quests)
                    self.assertEqual(code, int(len(allowed) != 3))
                    self.assertEqual(
                        [row["item_id"] for row in json.loads(output.read_text()) if row["status"] == "reachable"],
                        allowed,
                    )

    def test_copy_exclusions_apply_only_to_the_chosen_predecessor_chain(self):
        """Reject impossible catalogs and audit viable paths for the selected branches."""
        intro = {
            "scene_class": 11,
            "npc": {"data_id": 602, "position": [0, 0, 0], "radius": 2},
            "prerequisite_id": None,
            "action": {"complete_on_accept": True},
        }
        quests = [intro | {"mission_id": key} for key in (101, 102)]
        quests.append(
            {
                "scene_class": 11,
                "mission_id": 103,
                "npc": intro["npc"],
                "action": intro["action"],
                "prerequisite_any_of": [101, 102],
            }
        )
        for key, excluded in ((104, [101]), (105, [102])):
            quests.append(
                {
                    "scene_class": 11,
                    "mission_id": key,
                    "npc": intro["npc"],
                    "action": {
                        "copy_scene": {
                            "scene_class": key,
                            "min_level": 30,
                            "profession": 3,
                            "excluded_missions": excluded,
                        }
                    },
                    "items": [{"item_id": key, "quantity": 1}],
                }
            )
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            catalog = {"104": "Gem", "105": "Seal"}
            with self.assertRaisesRegex(ValueError, "Mission 105 excludes every prerequisite route"):
                report({"targets": []}, {"catalog": catalog}, output, missions=quests)
            quests.insert(2, intro | {"mission_id": 106})
            quests[3]["prerequisite_any_of"].append(106)
            for branches, expected in (([101], []), ([102], [104]), ([101, 102], [104]), ([106], [104, 105])):
                with self.subTest(branches=branches):
                    manifest = {
                        "catalog": catalog,
                        "available_targets": [],
                        "available_missions": branches + [103, 104, 105],
                        "level": 30,
                        "profession": 3,
                    }
                    report({"targets": []}, manifest, output, missions=quests)
                    rows = json.loads(output.read_text())
                    self.assertEqual([r["item_id"] for r in rows if r["status"] == "reachable"], expected)
                    if expected == [104]:
                        self.assertIn("conflict with (102,)", rows[1]["reason"])

    def test_mission_copy_uses_its_own_level_and_profession(self):
        """Match both individual and shared admission rules when checking rewards."""
        quest = {
            "scene_class": 11,
            "mission_id": 321,
            "npc": {"data_id": 5657, "position": [0, 0, 0], "radius": 2},
            "action": {"copy_scene": {"scene_class": 12, "min_level": 30, "profession": 3, "excluded_missions": []}},
            "items": [{"item_id": 1, "quantity": 1}],
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            admission = quest["action"]["copy_scene"]
            shared = {k: v for k, v in admission.items() if k != "profession"} | {"professions": [3, 4]}
            for profession, level, status, grouped in (
                (1, 30, 1, False),
                (3, 29, 1, False),
                (3, 30, 0, False),
                (1, 30, 1, True),
                (3, 30, 0, True),
                (4, 29, 1, True),
                (4, 30, 0, True),
            ):
                quest["action"]["copy_scene"] = shared if grouped else admission
                with self.subTest(profession=profession, level=level, grouped=grouped):
                    profile = {
                        "catalog": {"1": "Completion reward"},
                        "available_targets": [],
                        "available_missions": [321],
                        "profession": profession,
                        "level": level,
                    }
                    self.assertEqual(report({"targets": []}, profile, output, missions=quest), status)

    def test_festival_exchange_needs_an_open_visit_and_room_for_surplus_materials(self):
        manifest = {
            "catalog": {"1": "Leaf", "2": "Berry", "3": "Box", "4": "Book", "5": "Stone"},
            "available_targets": [[11, 12], [11, 13]],
            "visit_times": [100],
        }
        items = {i: BagItem(1 if i == 3 else 10, True, pickup_bound=True) for i in range(1, 6)}
        festival = {"run_id": 41, "starts_at": 100, "ends_at": 200, "offers": {"3": {"materials": {"1": 3, "2": 1}}}}
        profile = {
            "slots": 2,
            "items": {str(i): {"max_stack": item.max_stack, "bound": True} for i, item in items.items()},
            "reward_box": {"item_id": 3, "choices": [4, 5]},
            "festival": festival,
        }
        combat = {
            "targets": [
                {
                    "scene_class": 11,
                    "server_id": 11 + i,
                    "shared_respawn_ms": 1000,
                    "victory_drop": {"item_id": i, "quantity": 2},
                }
                for i in (1, 2)
            ]
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"

            def check(slots, expected):
                bag = replace(parse_bag(profile), slots=slots, items=items)
                code = report(combat, manifest, output, bag=bag)
                self.assertEqual(code, int(len(expected) != 5))
                rows = json.loads(output.read_text())
                self.assertEqual([r["item_id"] for r in rows if r["status"] == "reachable"], expected)
                return rows

            check(2, [1, 2])
            rows = check(3, [1, 2, 3, 4, 5])
            self.assertIn("Festival 41", rows[3]["reason"])
            manifest["visit_times"] = [99, 200]
            check(3, [1, 2])
            manifest["visit_times"] = [199]
            manifest["available_targets"].pop()
            check(3, [1])

    def test_calendar_sources_follow_visit_days_and_gift_reset(self):
        manifest = {"catalog": {"1": "First", "2": "Next", "3": "Gift", "4": "Last"}, "available_targets": []}
        bag = {"slots": 4, "items": {key: {"bound": True, "max_stack": 10} for key in manifest["catalog"]}}
        start = 86400
        reset = start + 3600
        calendar = {"starts_at": start, "rewards": [{"item_id": 1, "quantity": 1}, {"item_id": 2, "quantity": 2}]}
        gifts = {
            "utc_offset_minutes": 180,
            "rewards": [
                {"items": [{"item_id": 3, "quantity": 1}], "silver": 99},
                {"items": [{"item_id": 4, "quantity": 1}]},
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"

            def check(visits, expected):
                code = report(
                    {"targets": []},
                    manifest | {"visit_times": visits},
                    output,
                    bag=bag,
                    daily_sign_in=calendar,
                    new_server_gift=gifts,
                )
                self.assertEqual(code, int(len(expected) != 4))
                rows = json.loads(output.read_text())
                self.assertEqual([row["item_id"] for row in rows if row["status"] == "reachable"], expected)
                return rows

            check([], [])
            check([start - 1], [3])
            check([start, reset - 1], [1, 3])
            check([start, reset], [1, 3, 4])
            rows = check([start, reset, start + 86400], [1, 2, 3, 4])
            self.assertIn("Sign-in day 2", rows[1]["reason"])
            self.assertIn("Gift 2", rows[3]["reason"])
            check([start + 86400], [2, 3])
            check([start + 172800], [3])
            for visits in ([True], [-1], [start, start - 1], "now"):
                with self.subTest(visits=visits), self.assertRaises(ValueError):
                    check(visits, [])

    def test_failed_gift_cannot_unlock_later_bundles_or_leak_one_item(self):
        manifest = {"catalog": {"1": "A", "2": "B", "3": "C"}, "available_targets": [], "visit_times": [86400, 172800]}
        bag = {"slots": 1, "items": {key: {"bound": True, "max_stack": 1} for key in manifest["catalog"]}}
        gifts = {
            "rewards": [
                {"items": [{"item_id": 1, "quantity": 1}, {"item_id": 2, "quantity": 1}]},
                {"items": [{"item_id": 3, "quantity": 1}]},
            ]
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            self.assertEqual(report({"targets": []}, manifest, output, bag=bag, new_server_gift=gifts), 1)
            rows = json.loads(output.read_text())
            self.assertEqual([r["status"] for r in rows], ["missing"] * 3)
            self.assertIn("Gift 1", rows[0]["reason"])

    def test_box_needs_space_for_the_entire_choice(self):
        manifest = {
            "catalog": {"1": "Box", "2": "Plan", "3": "Stone"},
            "available_targets": [],
            "sources": [{"item_id": 1, "name": "Gift"}],
        }
        box = {"item_id": 1, "choices": [2, 3], "quantities": [1, 3]}
        bag = {
            "slots": 2,
            "items": {k: {"bound": True, "max_stack": 1} for k in manifest["catalog"]},
            "reward_box": box,
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            self.assertEqual(report({"targets": []}, manifest, output, bag=bag), 1)
            rows = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual([r["status"] for r in rows], ["reachable", "reachable", "missing"])
            bag["items"]["3"]["max_stack"] = 2
            self.assertEqual(report({"targets": []}, manifest, output, bag=bag), 0)
            for values in ([True, 1], [1, 0], [1], [1, 2, 3], None):
                box["quantities"] = values
                with self.subTest(values=values), self.assertRaises(ValueError):
                    parse_bag(bag)

    def test_event_offer_unlocks_box_choices_only_with_funded_open_purchase(self):
        manifest = {"catalog": {"1": "Box", "2": "Stone", "3": "Tome"}, "available_targets": []}
        bag = {
            "slots": 2,
            "items": {key: {"bound": True, "max_stack": 1} for key in manifest["catalog"]},
            "reward_box": {"item_id": 1, "choices": [2, 3]},
        }
        event = {
            "version": 1,
            "start": 20261125000000,
            "end": 20261201235959,
            "min_level": 30,
            "starting_yuanbao": 6,
            "coin_price": 2,
            "coin_limit": 3,
            "token_limit": 3,
            "max_save_index": 0,
            "offer": {
                "goods_id": 9,
                "save_index": 0,
                "item_id": 1,
                "stack": 1,
                "count_limit": 2,
                "min_level": 45,
                "price": 3,
            },
        }
        start = 1795536000
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            for visits, level, changes, allowed in (
                ([], 45, {}, False),
                ([start - 1], 45, {}, False),
                ([start + 7 * 86400], 45, {}, False),
                ([start], 45, {"enabled": False}, False),
                ([start], 44, {}, False),
                ([start], 45, {"starting_yuanbao": 5}, False),
                ([start], 45, {"coin_limit": 2}, False),
                ([start], 45, {"offer": event["offer"] | {"stack": 3}}, False),
                ([start - 1, start], 45, {}, True),
                ([start + 7 * 86400 - 1], 45, {}, True),
            ):
                with self.subTest(visits=visits, level=level, changes=changes):
                    profile = manifest | {"level": level, "visit_times": visits}
                    code = report({"targets": []}, profile, output, bag=bag, token_shop=event | changes)
                    self.assertEqual(code, int(not allowed))
                    rows = json.loads(output.read_text())
                    self.assertEqual([r["status"] for r in rows], ["reachable" if allowed else "missing"] * 3)
                    if allowed:
                        self.assertIn("Event 1 offer 9", rows[1]["reason"])
                        self.assertIn("Box 1", rows[1]["reason"])

    def test_exchange_combines_starting_balance_with_one_mission_grant(self):
        manifest = {"catalog": {"1": "Voucher", "2": "Order"}, "available_targets": [], "available_missions": [701]}
        quest = {
            "scene_class": 41,
            "mission_id": 701,
            "npc": {"data_id": 602, "position": [0, 0, 0], "radius": 1},
            "action": {"position": [3, 0, 0], "radius": 0.5},
            "items": [{"item_id": 1, "quantity": 1}],
        }
        offer = {"item_id": 2, "price": 10, "daily_limit": 1, "max_purchase": 1, "min_level": 1, "bound": True}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            for balance, currency, expected in ((6, GLORY_COIN, 0), (5, GLORY_COIN, 1), (6, HONOR_COIN, 1)):
                with self.subTest(balance=balance, currency=currency):
                    bag = BagProfile(2, {1: BagItem(1, True, wallet_credit=(currency, 4)), 2: BagItem(1, True)})
                    exchange = {"starting_glory_coins": balance, "day_start_hour_utc": 4, "offers": {"1": offer}}
                    code = report({"targets": []}, manifest, output, missions=quest, bag=bag, exchange=exchange)
                    self.assertEqual(code, expected)
                    if not expected:
                        reason = json.loads(output.read_text())[1]["reason"]
                        self.assertIn("Mission 701 -> Exchange 1", reason)
                        self.assertIn("plus 6 starting GloryCoins", reason)

    def test_exchange_funds_follow_one_eligible_mission_path(self):
        base = {
            "scene_class": 11,
            "npc": {"data_id": 602, "position": [0, 0, 0], "radius": 2},
            "action": {"complete_on_accept": True},
        }
        token = [{"item_id": 1, "quantity": 1}]
        intro = [base | {"mission_id": key, "prerequisite_id": None, "items": token} for key in (101, 102)]
        choice = base | {"mission_id": 103, "prerequisite_any_of": [101, 102]}
        follow = base | {
            "mission_id": 104,
            "items": token,
            "action": {
                "copy_scene": {"scene_class": 104, "min_level": 30, "profession": 3, "excluded_missions": [101]}
            },
        }
        offer = {"item_id": 2, "price": 10, "daily_limit": 1, "max_purchase": 1, "min_level": 1, "bound": True}
        exchange = {"starting_glory_coins": 2, "day_start_hour_utc": 4, "offers": {"1": offer}}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            for available, limit, expected in (
                ([101, 102, 103], 2, 1),
                ([101, 103, 104], 2, 1),
                ([101, 102, 103, 104], 1, 1),
                ([101, 102, 103, 104], 2, 0),
            ):
                with self.subTest(available=available, limit=limit):
                    manifest = {
                        "catalog": {"1": "Voucher", "2": "Order"},
                        "available_targets": [],
                        "available_missions": available,
                        "level": 30,
                        "profession": 3,
                    }
                    bag = BagProfile(1, {1: BagItem(limit, True, wallet_credit=(GLORY_COIN, 4)), 2: BagItem(1, True)})
                    code = report(
                        {"targets": []}, manifest, output, missions=[*intro, choice, follow], bag=bag, exchange=exchange
                    )
                    self.assertEqual(code, expected)
                    if not expected:
                        reason = json.loads(output.read_text())[1]["reason"]
                        self.assertIn("102 -> 103 -> 104", reason)
                        self.assertNotIn("101", reason)

    def test_exchange_funds_mix_denominations_only_in_the_same_wallet_and_level(self):
        manifest = {
            "catalog": {"1": "Small", "2": "Large", "3": "Prize"},
            "level": 5,
            "available_targets": [],
            "available_missions": [701, 702],
        }
        quest = {
            "scene_class": 11,
            "npc": {"data_id": 602, "position": [0, 0, 0], "radius": 2},
            "action": {"complete_on_accept": True},
        }
        missions = [quest | {"mission_id": 700 + key, "items": [{"item_id": key, "quantity": 1}]} for key in (1, 2)]
        offer = {"item_id": 3, "price": 10, "daily_limit": 1, "max_purchase": 1, "min_level": 1, "bound": True}
        exchange = {"starting_glory_coins": 1, "day_start_hour_utc": 4, "offers": {"1": offer}}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            for currency, level, value, expected in (
                (GLORY_COIN, 5, 6, 0),
                (HONOR_COIN, 5, 6, 1),
                (GLORY_COIN, 6, 6, 1),
                (GLORY_COIN, 5, 5, 1),
            ):
                with self.subTest(currency=currency, level=level, value=value):
                    bag = BagProfile(
                        2,
                        {
                            1: BagItem(1, True, wallet_credit=(GLORY_COIN, 3)),
                            2: BagItem(1, True, min_level=level, wallet_credit=(currency, value)),
                            3: BagItem(1, True),
                        },
                    )
                    code = report({"targets": []}, manifest, output, missions=missions, bag=bag, exchange=exchange)
                    self.assertEqual(code, expected)
                    if not expected:
                        reason = json.loads(output.read_text())[2]["reason"]
                        self.assertIn("701 -> 702", reason)
                        self.assertIn("1 x 1", reason)
                        self.assertIn("1 x 2", reason)

    def test_exchange_keeps_sign_in_and_gift_inventories_separate_and_checks_wallet_limit(self):
        manifest = {"catalog": {"1": "Small", "2": "Large", "3": "Prize"}, "available_targets": []}
        bag = BagProfile(
            2,
            {
                1: BagItem(1, True, wallet_credit=(GLORY_COIN, 3)),
                2: BagItem(1, True, wallet_credit=(GLORY_COIN, 6)),
                3: BagItem(1, True),
            },
        )
        calendar = {"starts_at": 86400, "rewards": [{"item_id": 1, "quantity": 1}, {"item_id": 2, "quantity": 1}]}
        gift = {"rewards": [{"items": [{"item_id": 2, "quantity": 1}]}]}
        limit = 2**31 - 1
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            for visits, balance, price, expected in (
                ([86400], 1, 10, 1),
                ([86400, 172800], 1, 10, 0),
                ([86400], limit - 2, limit, 1),
                ([86400], limit - 3, limit, 0),
            ):
                with self.subTest(visits=visits, balance=balance):
                    offer = {
                        "item_id": 3,
                        "price": price,
                        "daily_limit": 1,
                        "max_purchase": 1,
                        "min_level": 1,
                        "bound": True,
                    }
                    exchange = {"starting_glory_coins": balance, "offers": {"1": offer}}
                    code = report(
                        {"targets": []},
                        manifest | {"visit_times": visits},
                        output,
                        bag=bag,
                        daily_sign_in=calendar,
                        new_server_gift=gift,
                        exchange=exchange,
                    )
                    self.assertEqual(code, expected)

    def test_from_start_gather_make_byproduct_and_hero_exchange(self):
        manifest = {
            "catalog": {"1": "Herb", "2": "Tea", "3": "Residue", "4": "Prize"},
            "available_targets": [],
            "available_gather_points": [[592, 7, 0]],
            "level": 9,
        }
        bag = {"slots": 4, "items": {key: {"bound": False, "max_stack": 10} for key in manifest["catalog"]}}
        craft = {
            "starting_vigor": 11,
            "min_role_level": 9,
            "gather_level": 1,
            "cooking_level": 2,
            "source": {
                "scene_class": 592,
                "pos_id": 7,
                "index": 0,
                "position": [1, 0, 0],
                "radius": 2,
                "item_id": 1,
                "quantity": 2,
                "vigor": 4,
                "skill_level": 1,
                "respawn_seconds": 5,
            },
            "recipe": {
                "item_id": 2,
                "quantity": 1,
                "material_id": 1,
                "material_quantity": 3,
                "vigor": 3,
                "skill_level": 2,
                "byproduct": {"item_id": 3, "quantity": 1, "chance": 0.1},
            },
        }
        exchange = {
            "starting_glory_coins": 10,
            "day_start_hour_utc": 4,
            "offers": {
                "1": {"item_id": 4, "price": 10, "daily_limit": 1, "max_purchase": 1, "min_level": 9, "bound": True}
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"

            def missing():
                code = report({"targets": []}, manifest, output, bag=bag, craft=craft, exchange=exchange)
                rows = json.loads(output.read_text(encoding="utf-8"))
                ids = [row["item_id"] for row in rows if row["status"] == "missing"]
                self.assertEqual(code, int(bool(ids)))
                return ids

            self.assertEqual(missing(), [])
            craft["starting_vigor"] = 10
            exchange["starting_glory_coins"] = 9
            self.assertEqual(missing(), [2, 3, 4])
            craft["starting_vigor"] = 11
            craft["gather_limit"] = 1
            self.assertEqual(missing(), [2, 3, 4])
            craft["gather_limit"] = 2
            craft["recipe"]["byproduct"]["chance"] = 0
            self.assertEqual(missing(), [3, 4])
            craft["source"]["respawn_seconds"] = None
            self.assertEqual(missing(), [2, 3, 4])
            manifest["available_gather_points"] = []
            self.assertEqual(missing(), [1, 2, 3, 4])

    def test_start_scene_checks_both_attack_and_pickup_without_trusting_target_flags(self):
        scene = Scene(
            592, (0, 0, 0), npcs=(SceneNpc(6667, 22964, (3, 0, 0), 1, 2), SceneNpc(6671, 22964, (5, 0, 0), 1, 2))
        )
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": 41, "min_level": 2, "damage": 1, "radius": 6, "cooldown_ms": 1000}
            ],
            "targets": [
                {
                    "scene_class": 592,
                    "server_id": actor,
                    "hp": 1,
                    "shared_respawn_ms": 60000,
                    "victory_drop": {"item_id": item, "quantity": 1},
                }
                for actor, item in [(6667, 6000), (6671, 6100)]
            ],
        }
        bag = BagProfile(4, {i: BagItem(99, True, pickup_bound=True) for i in (6000, 6100)})
        manifest = {
            "catalog": {"6000": "Healing", "6100": "Mana"},
            "level": 1,
            "profession": 1,
            "available_targets": [[592, 6667], [592, 6671]],
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"

            def check():
                code = report(combat, manifest, output, start_scene=scene, bag=bag)
                rows = json.loads(output.read_text(encoding="utf-8"))
                self.assertEqual(code, int(any(row["status"] == "missing" for row in rows)))
                return [row["item_id"] for row in rows if row["status"] == "reachable"]

            self.assertEqual(check(), [])
            manifest["level"] = 2
            self.assertEqual(check(), [6000])
            manifest["walk_routes"] = [[[1, 0, 0]]]
            self.assertEqual(check(), [6000, 6100])
            with patch.object(Scene, "accepts_move", return_value=False):
                self.assertEqual(check(), [6000])
            manifest["profession"] = 2
            self.assertEqual(check(), [])
            manifest["profession"] = 1
            combat["attacks"][0]["radius"] = 1
            self.assertEqual(check(), [])
            bag.items[6100] = BagItem(99, True)
            with self.assertRaisesRegex(ValueError, "6100"):
                check()

    def test_activity_silver_reaches_each_vendor_offer_independently(self):
        scene = Scene(
            11, (0, 0, 0), npcs=(SceneNpc(6001, 1007, (1, 0, 0), 1, 2), SceneNpc(6002, 22505, (2, 0, 0), 1, 2))
        )
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": 41, "min_level": 1, "damage": 1, "radius": 2, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": 11, "server_id": 6001, "hp": 1}],
        }
        manifest = {
            "catalog": {"802": "Silver", "2": "Ore", "3": "Herb"},
            "profession": 1,
            "available_shops": [91],
            "level": 15,
        }
        activity = {
            "minimum_level": 15,
            "defeat": {"activity_id": 20, "npc_data_id": 1007, "points": 20, "limit": 1},
            "reward": {"award_index": 0, "required_points": 20, "item_id": 802, "quantity": 1},
        }
        bag = BagProfile(
            1, {802: BagItem(99, True, wallet_credit=(0, 10000)), 2: BagItem(1, True), 3: BagItem(1, True)}
        )
        offer = {"item_id": 2, "buy_currency": 0, "buy_price": 10000, "sell_currency": 0, "sell_price": 1}
        shop = {
            "shop_id": 91,
            "scene_class": 11,
            "npc_data_id": 22505,
            "radius": 2,
            "starting_balances": {"0": 0},
            "offers": {"62": offer, "63": offer | {"item_id": 3}},
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            for radius, level, expected in ((2, 15, [2, 3, 802]), (1, 15, [802]), (2, 14, [])):
                shop["radius"] = radius
                report(
                    combat,
                    manifest | {"level": level},
                    output,
                    start_scene=scene,
                    bag=bag,
                    shop=shop,
                    activeness=activity,
                )
                rows = json.loads(output.read_text())
                self.assertEqual([r["item_id"] for r in rows if r["status"] == "reachable"], expected)

    def test_milestone_vouchers_fund_an_exchange_only_after_a_successful_claim(self):
        scene = Scene(11, (0, 0, 0), npcs=(SceneNpc(6001, 6191, (1, 0, 0), 1, 2),))
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": 41, "min_level": 1, "damage": 1, "radius": 2, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": 11, "server_id": 6001, "hp": 1}],
        }
        manifest = {"catalog": {"51": "Voucher", "52": "Order"}, "profession": 1, "level": 10}
        activity = {
            "minimum_level": 10,
            "defeat": {"activity_id": 5, "npc_data_id": 6191, "points": 7, "limit": 2},
            "reward": {"award_index": 1, "required_points": 7, "item_id": 51, "quantity": 2},
        }
        offer = {"item_id": 52, "price": 10, "daily_limit": 1, "max_purchase": 1, "min_level": 1, "bound": True}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            for slots, points, initial, expected in ((2, 7, 2, 0), (1, 7, 2, 1), (2, 14, 2, 1), (2, 7, 1, 1)):
                with self.subTest(slots=slots, points=points, initial=initial):
                    activity["reward"]["required_points"] = points
                    bag = BagProfile(slots, {51: BagItem(1, True, wallet_credit=(GLORY_COIN, 4)), 52: BagItem(1, True)})
                    exchange = {"starting_glory_coins": initial, "offers": {"1": offer}}
                    code = report(
                        combat, manifest, output, start_scene=scene, bag=bag, activeness=activity, exchange=exchange
                    )
                    self.assertEqual(code, expected)
                    order = json.loads(output.read_text())[1]
                    self.assertEqual(order["status"], "missing" if expected else "reachable")
                    if not expected:
                        self.assertIn("Activeness", order["reason"])
                        self.assertIn("2 x 51", order["reason"])

    def test_activeness_milestones_require_reachable_personal_targets_and_space(self):
        scene = Scene(11, (0, 0, 0), npcs=tuple(SceneNpc(i, 6191, (i - 6000, 0, 0), 1, 2) for i in (6001, 6002)))
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": 41, "min_level": 1, "damage": 1, "radius": 2, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": 11, "server_id": i, "hp": 1} for i in (6001, 6002)],
        }
        activity = {
            "minimum_level": 10,
            "defeat": {"activity_id": 5, "npc_data_id": 6191, "points": 7, "limit": 2},
            "reward": {"award_index": 1, "required_points": 7, "item_id": 51, "quantity": 1},
            "additional_rewards": [
                {"claim_id": 2, "award_index": 2, "required_points": 14, "item_id": 52, "quantity": 2}
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            for level, radius, slots, expected in (
                (9, 2, 2, []),
                (10, 1, 2, [51]),
                (10, 2, 1, [51]),
                (10, 2, 2, [51, 52]),
            ):
                with self.subTest(level=level, radius=radius, slots=slots):
                    manifest = {"catalog": {"51": "First", "52": "Second"}, "profession": 1, "level": level}
                    bag = BagProfile(slots, {i: BagItem(1, True) for i in (51, 52)})
                    combat["attacks"][0]["radius"] = radius
                    report(combat, manifest, output, start_scene=scene, bag=bag, activeness=activity)
                    rows = json.loads(output.read_text())
                    self.assertEqual([r["item_id"] for r in rows if r["status"] == "reachable"], expected)

            combat["targets"][0]["requires_defeated"] = [6002]
            combat["attacks"][0]["radius"] = 1
            report(combat, manifest, output, start_scene=scene, bag=bag, activeness=activity)
            self.assertFalse(any(row["status"] == "reachable" for row in json.loads(output.read_text())))
            with self.assertRaisesRegex(ValueError, "start scene"):
                report(combat, manifest, output, bag=bag, activeness=activity)
            objective = activity.pop("defeat")
            objective["mission_id"] = objective.pop("npc_data_id")
            activity["copy_completion"] = objective
            with self.assertRaisesRegex(ValueError, "defeat objective"):
                report(combat, manifest, output, start_scene=scene, bag=bag, activeness=activity)

    def test_start_route_must_reach_mission_npc_and_turn_in(self):
        scene = Scene(11, (0, 0, 0))
        mission = {
            "scene_class": 11,
            "mission_id": 701,
            "action": {"position": [2, 0, 0], "radius": 1},
            "npc": {"data_id": 12, "position": [2, 0, 0], "radius": 1},
            "turn_in_npc": {"data_id": 13, "position": [4, 0, 0], "radius": 1},
            "items": [{"item_id": 42, "quantity": 1}],
        }
        manifest = {"catalog": {"42": "Reward"}, "profession": 1, "available_missions": [701]}
        bag = BagProfile(4, {42: BagItem(99, True)})
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            for route, expected in (([], 1), ([[[1, 0, 0]]], 1), ([[[1, 0, 0], [2, 0, 0], [3, 0, 0]]], 0)):
                with self.subTest(route=route):
                    manifest["walk_routes"] = route
                    self.assertEqual(
                        report({"targets": []}, manifest, output, start_scene=scene, bag=bag, missions=mission),
                        expected,
                    )
            mission["turn_in_npc"]["scene_class"] = 12
            self.assertEqual(report({"targets": []}, manifest, output, start_scene=scene, bag=bag, missions=mission), 1)

    def test_loot_quest_without_scene_cannot_confirm_personal_victories(self):
        quest = {
            "scene_class": 11,
            "mission_id": 321,
            "npc": {"data_id": 5657, "position": [0, 0, 0], "radius": 2},
            "action": {"loot": {"npc_data_id": 6191, "count": 4, "per_defeat": 1}},
            "items": [{"item_id": 42, "quantity": 1}],
        }
        manifest = {"catalog": {"42": "Reward"}, "available_targets": [], "available_missions": [321], "profession": 1}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            self.assertEqual(report({"targets": []}, manifest, output, missions=quest), 1)
            row = json.loads(output.read_text(encoding="utf-8"))[0]
            self.assertEqual(row["status"], "missing")

    def test_loot_quest_needs_enough_personal_victories_and_only_grants_turn_in_reward(self):
        scene = Scene(11, (0, 0, 0), npcs=tuple(SceneNpc(i, 6191, (i - 6000, 0, 0), 1, 2) for i in range(6001, 6005)))
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": 41, "min_level": 1, "damage": 1, "radius": 3, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": 11, "server_id": i, "hp": 1} for i in range(6001, 6005)],
        }
        quest = {
            "scene_class": 11,
            "mission_id": 321,
            "npc": {"data_id": 5657, "position": [0, 0, 0], "radius": 2},
            "action": {"loot": {"npc_data_id": 6191, "count": 4, "per_defeat": 1}},
            "items": [{"item_id": 42, "quantity": 1}],
        }
        bag = BagProfile(4, {i: BagItem(99, True, pickup_bound=True) for i in (42, 1030)})
        manifest = {"catalog": {"42": "Reward", "1030": "Petal"}, "profession": 1, "available_missions": [321]}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"

            def check():
                self.assertEqual(report(combat, manifest, output, start_scene=scene, bag=bag, missions=quest), 1)
                return {r["item_id"] for r in json.loads(output.read_text()) if r["status"] == "reachable"}

            self.assertEqual(check(), set())
            quest["action"]["loot"]["count"] = 3
            self.assertEqual(check(), {42})
            combat["targets"][0]["requires_defeated"] = [6004]
            self.assertEqual(check(), set())
            quest["action"]["loot"]["count"] = 4
            manifest["walk_routes"] = [[[1, 0, 0]]]
            self.assertEqual(check(), {42})
            del combat["targets"][0]["requires_defeated"]
            combat["targets"][-1]["shared_respawn_ms"] = 60000
            self.assertEqual(check(), set())
            quest["action"]["loot"]["per_defeat"] = 2
            self.assertEqual(check(), {42})
            manifest["available_missions"] = []
            self.assertEqual(check(), set())
