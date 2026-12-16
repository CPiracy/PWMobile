import unittest

from prepare_global_item_combine import combine_chains, item_combine_profile

from pwm.game.global_inventory import parse_bag
from pwm.game.global_item_combine import item_combine_request, parse_item_combine


class ItemCombineTest(unittest.TestCase):
    def test_selected_formula_profile_uses_positive_source_material_and_product(self):
        rows = {
            12: {"m_ProductId": 5001, "m_Stuff": [5000, -1, -1, -1], "m_StuffCount": [3, -1, -1, -1]},
            13: {"m_ProductId": 5002, "m_Stuff": [5001, -1, -1, -1], "m_StuffCount": [3, -1, -1, -1]},
        }
        profile = item_combine_profile(rows, [12, 13])
        bag = parse_bag(
            {"slots": 2, "items": {str(item): {"max_stack": 999, "bound": True} for item in (5000, 5001, 5002)}}
        )
        recipes = parse_item_combine(profile, bag)
        self.assertEqual((recipes[12].material, recipes[12].quantity, recipes[12].product), (5000, 3, 5001))
        self.assertEqual((recipes[13].material, recipes[13].quantity, recipes[13].product), (5001, 3, 5002))
        self.assertEqual(parse_item_combine(None, None), {})
        with self.assertRaisesRegex(ValueError, "different configured backpack items"):
            parse_item_combine({"12": profile["12"] | {"product": 5003}}, bag)

        for selected, bad_row in (
            (99, {}),
            (12, {"m_StuffCount": [3, 2, -1, -1]}),
            (12, {"m_Stuff": [5000, 6000, -1, -1], "m_StuffCount": [3, 2, -1, -1]}),
        ):
            with self.subTest(selected=selected, bad_row=bad_row), self.assertRaises(ValueError):
                item_combine_profile(rows | {12: rows[12] | bad_row}, [selected])

    def test_base_material_exports_all_supported_branches_in_formula_order(self):
        """Export branches funded by the seed, including paths around a cycle.

        Keep both formulas for one product. Ignore recipes with extra inputs
        and cycles that have no starting material from the selected seeds.
        """
        rows = {
            22: {"m_ProductId": 5003, "m_Stuff": [5001], "m_StuffCount": [2]},
            21: {"m_ProductId": 5001, "m_Stuff": [5000], "m_StuffCount": [3]},
            24: {"m_ProductId": 5001, "m_Stuff": [5003], "m_StuffCount": [1]},
            25: {"m_ProductId": 5004, "m_Stuff": [5001, 9000], "m_StuffCount": [1, 1]},
            26: {"m_ProductId": 6000, "m_Stuff": [6001], "m_StuffCount": [1]},
            27: {"m_ProductId": 6001, "m_Stuff": [6000], "m_StuffCount": [1]},
            29: {"m_ProductId": 5003, "m_Stuff": [5000], "m_StuffCount": [8]},
        }
        profile = combine_chains(rows, [5000])
        self.assertEqual(list(profile), ["21", "22", "24", "29"])
        self.assertEqual(profile, item_combine_profile(rows, (21, 22, 24, 29)))
        self.assertEqual(combine_chains(rows, [9999]), {})
        with self.assertRaisesRegex(ValueError, "base item"):
            combine_chains(rows, [-1])

    def test_packet_requires_single_cycle_and_explicit_boolean_binding_mode(self):
        """Accept both binding modes and reject requests outside one supported cycle."""
        for option, expected in (("00", (12, False)), ("01", (12, True))):
            with self.subTest(option=option):
                self.assertEqual(item_combine_request(bytes.fromhex(f"08 0c 10 01 18 {option}")), expected)
        for payload in (
            "",
            "08 0c 10 01",
            "08 0c 10 01 18 02",
            "08 0c 10 02 18 00",
            "08 0c 10 01 18 00 20 00",
            "08 0c 10 01 18 00 18 00",
            "08 80",
            "0a 01 0c 10 01 18 00",
            "08 00 10 01 18 00",
        ):
            with self.subTest(payload=payload):
                self.assertIsNone(item_combine_request(bytes.fromhex(payload)))
