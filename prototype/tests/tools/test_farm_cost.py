"""Check farm estimates against small closed-form cases."""

import unittest

from farm_catalog import catalog_rows, compound_costs
from farm_cost import batch_cost, distribution, effort

from pwm.game.global_combat import VictoryDropPool


class FarmCostTest(unittest.TestCase):
    def test_batch_uses_ceiling_and_charges_each_operation(self):
        self.assertEqual(batch_cost(5, 10, 10, 5), (1, 15))
        self.assertEqual(batch_cost(15, 10, 10, 5, batches=2), (3, 40))
        with self.assertRaises(ValueError):
            batch_cost(1, 0, 10, 5)

    def test_first_round_only_does_not_reroll_the_second_round(self):
        pool = VictoryDropPool.parse(
            {
                "rolls": 2,
                "count_weights": [1, 1, 0, 0],
                "entries": [
                    {"item_id": 1, "weight": 1, "quantity": 2, "first_roll_only": True},
                    {"item_id": 2, "weight": 1, "quantity": 1},
                ],
            }
        )
        self.assertEqual(distribution(pool, 1), {0: 0.75, 2: 0.25})
        self.assertEqual(distribution(pool, 2), {0: 0.5625, 1: 0.375, 2: 0.0625})
        self.assertEqual(distribution(pool, 3), {0: 1})

    def test_kills_until_required_quantity_includes_overshoot_and_bad_luck(self):
        self.assertEqual(effort({0: 0.5, 1: 0.5}, 1), (2, 1, 4))
        self.assertEqual(effort({0: 0.5, 2: 0.5}, 3), (4, 3, 7))
        self.assertEqual(effort({1: 1}, 4), (4, 4, 4))
        self.assertIsNone(effort({0: 1}, 1))
        self.assertEqual(effort({0: 0.999999, 1: 0.000001}, 1, limit=100)[1:], (None, None))

    def test_chain_keeps_the_cheapest_path_and_does_not_invent_mixed_material_recipes(self):
        def formula(product, materials, amounts):
            return {"m_ProductId": product, "m_Stuff": materials, "m_StuffCount": amounts}

        recipes = {
            9: formula(4, [3], [2]),
            8: formula(3, [2], [5]),
            7: formula(2, [1, -1], [6, -1]),
            10: formula(4, [1], [80]),
            11: formula(1, [4], [1]),
            12: formula(5, [1, 2], [1, 1]),
        }
        self.assertEqual(compound_costs(recipes, [1]), {(2, 1): (6, 7), (3, 1): (30, 8), (4, 1): (60, 9)})

    def test_activity_units_are_separate_from_combat_drops(self):
        data = {
            "Gather": {1: {"m_Produce": 100, "m_CostActiveValue": 10, "m_LifeSkillType": 2}},
            "LifeSkillMaking": {200: {"m_MaterialID": 100, "m_MaterialNum": 5, "m_CostActiveValue": 5}},
            "MisLootItem": {37: {"m_NpcDateID": 90}},
            "CompoundFormula": {},
        }
        missions = {11: {"LogicType": "6", "LogicID0": "37", "LogicID1": "-1", "LogicID2": "-1"}}
        text = {11: {"ProgressText0": "{0}{1}/4"}}
        self.assertEqual(
            list(catalog_rows(data.get, missions, text, {}, 2)),
            [("craft", 200, 100, 5, "", 3, 3, 3, 35, 2), ("quest", 11, 90, 4, "", 4, 4, 4, "", 0)],
        )
