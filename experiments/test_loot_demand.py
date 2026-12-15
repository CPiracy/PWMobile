"""Check demand filtering and acquisition blocker grouping."""

import unittest

from loot_demand import group_demand


class LootDemandTest(unittest.TestCase):
    def test_only_referenced_unreachable_items_are_grouped(self):
        rows = [
            {"item_id": 1, "name": "Ore", "status": "missing", "reason": "No acquisition source configured"},
            {"item_id": 2, "name": "Tea", "status": "reachable", "reason": "Shop"},
            {"item_id": 3, "name": "Dust", "status": "missing", "reason": "Exchange: unreachable prerequisites 1"},
            {"item_id": 4, "name": "Unused", "status": "missing", "reason": "No acquisition source configured"},
            {"item_id": 5, "name": "Lock", "status": "excluded", "reason": "Internal"},
        ]
        groups = group_demand(rows, {"sources": [{"name": "Trade", "requires": [1, 2, 3, 5]}]},
                              {"7": {"material": 1, "quantity": 3, "product": 2}})
        self.assertEqual(list(groups), ["excluded", "no_source", "prerequisite"])
        self.assertEqual([r["item_id"] for r in groups["no_source"]], [1])
        self.assertEqual(groups["no_source"][0]["demand"], ["Combine 7", "Trade"])
        self.assertEqual(groups["prerequisite"][0]["item_id"], 3)
        self.assertEqual(groups["excluded"][0]["item_id"], 5)

    def test_craft_material_is_demanded_but_product_is_not(self):
        rows = [{"item_id": i, "name": str(i), "status": "missing", "reason": "No acquisition source configured"}
                for i in (1, 2)]
        groups = group_demand(rows, {}, {}, {"recipe": {"material_id": 1, "item_id": 2}})
        self.assertEqual([r["item_id"] for r in groups["no_source"]], [1])
        self.assertEqual(groups["no_source"][0]["demand"], ["Craft 2"])

    def test_invalid_material_id_never_matches_an_integer(self):
        for value in (True, 1.0, "1", 0, -1):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "item ID"):
                group_demand([{"item_id": 1, "status": "reachable", "reason": "Shop"}],
                             {}, {"7": {"material": value}})

    def test_unknown_demand_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "42"):
            group_demand([], {"sources": [{"name": "Trade", "requires": [42]}]}, {})

    def test_unavailable_and_zero_weight_are_separate(self):
        rows = [{"item_id": 1, "name": "A", "status": "missing", "reason": "Target: source unavailable"},
                {"item_id": 2, "name": "B", "status": "missing", "reason": "Drop: non-positive weight"}]
        groups = group_demand(rows, {"sources": [{"name": "Use", "requires": [1, 2]}]}, {})
        self.assertEqual(set(groups), {"unavailable", "zero_weight"})
