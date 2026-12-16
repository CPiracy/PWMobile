"""Check demand filtering and acquisition blocker grouping."""

from io import StringIO
import unittest

from loot_demand import forge_materials, group_demand


class LootDemandTest(unittest.TestCase):
    def forge_input(self, *rows):
        fields = ["Id", "ShowItemId"]
        for index in range(1, 5):
            fields.extend((f"StuffId{index}", f"StuffCount{index}"))
        fields.extend(("EnhanceStuffId", "EnhanceStuffCount"))
        return StringIO("\t".join(fields) + "\nINT\tINT\n" + "\n".join(rows))

    def test_forge_separates_upgrade_materials_and_filters_proven_inputs(self):
        table = self.forge_input("5\t8\t7\t1\t-1\t-1\t-1\t-1\t8\t2\t9\t1",
                                 "6\t9\t8\t2\t7\t4\t9\t3\t-1\t-1\t-1\t-1")
        rows = [{"item_id": i, "status": "unreviewed", "reason": "Not yet audited"} for i in (8, 9)]
        rows.append({"item_id": 7, "status": "reachable", "reason": "Quest"})
        result = group_demand(rows, {}, {}, forge=forge_materials(table))
        self.assertEqual([row["demand"] for row in result["unreviewed"]],
                         [["Forge 5", "Forge 6"], ["Enhance 5", "Forge 6"]])

    def test_preview_requiring_the_same_item_does_not_explain_first_acquisition(self):
        table = self.forge_input("1\t8\t8\t3" + "\t-1" * 8,
                                 "2\t9\t8\t1" + "\t-1" * 8,
                                 "3\t10\t9\t1" + "\t-1" * 8)
        rows = [{"item_id": i, "status": "missing", "reason": "No source"} for i in (8, 9)]
        result = group_demand(rows, {}, {}, forge=forge_materials(table))
        self.assertEqual([row["forge_previews"] for row in result["no_source"]], [[], [2]])

    def test_invalid_forge_table_cannot_hide_missing_materials(self):
        normal = "7\t5\t1\t1" + "\t-1" * 8
        for table in (self.forge_input(normal, normal), self.forge_input(normal[:-2] + "1"),
                      self.forge_input(normal.replace("1\t1", "1\t0")), StringIO("Id\n5")):
            with self.subTest(table=table.getvalue()), self.assertRaises(ValueError):
                list(forge_materials(table))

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
