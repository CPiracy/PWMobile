"""Verify the acquisition report against active targets and authored sources."""

import json
from pathlib import Path
import tempfile
import unittest

from audit_loot import report


class AuditLootTest(unittest.TestCase):
    def test_only_active_targets_unlock_recipe_inputs(self):
        manifest = {"catalog": {"1": "Ore", "2": "Bar", "3": "Stone", "4": "Marker"},
                    "excluded": {"4": "Internal"},
                    "sources": [{"item_id": 2, "name": "Forge", "requires": [1]}],
                    "available_targets": [[592, 6667]]}
        combat = {"targets": [{"scene_class": 592, "server_id": 6667, "victory_drop_pool_id": 22000},
                              {"scene_class": 592, "server_id": 6671,
                               "victory_drop": {"item_id": 3, "quantity": 1}}],
                  "victory_drop_pools": {"22000": {"entries": [{"item_id": 1, "weight": 1, "quantity": 1}]}}}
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

    def test_full_bag_catalog_checks_mission_box_and_affordable_npc_offers(self):
        manifest = {"catalog": {"1": "Box", "2": "Silver", "3": "Stone", "4": "Ore"},
                    "available_targets": [], "available_missions": [701], "available_shops": [91]}
        bag = {"slots": 4, "items": {key: {"bound": True, "max_stack": 1} for key in manifest["catalog"]},
               "reward_box": {"item_id": 1, "choices": [2, 3]}}
        quest = {"scene_class": 41, "mission_id": 701,
                 "npc": {"data_id": 602, "position": [0, 0, 0], "radius": 1},
                 "action": {"position": [3, 0, 0], "radius": 0.5}, "items": [{"item_id": 1, "quantity": 1}]}
        shop = {"shop_id": 91, "scene_class": 41, "npc_data_id": 612, "radius": 2,
                "starting_balances": {"0": 7},
                "offers": {"62": {"item_id": 4, "buy_currency": 0, "buy_price": 7,
                                  "sell_currency": 0, "sell_price": 1}}}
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
            self.assertEqual([row["status"] for row in json.loads(output.read_text(encoding="utf-8"))],
                             ["missing"] * 4)
            bag["items"]["5"] = {"bound": False, "max_stack": 3}
            with self.assertRaisesRegex(ValueError, "5"):
                check()
