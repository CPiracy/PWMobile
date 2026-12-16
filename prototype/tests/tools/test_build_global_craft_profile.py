import tempfile
import unittest
from pathlib import Path

from build_global_craft_profile import craft_profile, rank_profile

from pwm.game.global_craft import parse_craft
from pwm.game.global_inventory import parse_bag


class GlobalCraftProfileTest(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.tables = Path(self.temp)
        (self.tables / "Gather_JD.txt").write_text("Id\tNormalProNum\n301\t10\n", encoding="utf-8")
        (self.tables / "LifeSkillMaking_JD.txt").write_text("Id\tProductNum\n6200\t50\n", encoding="utf-8")
        self.positions = {
            7: {
                "m_SceneId": 93,
                "m_GatherId": 301,
                "m_IsFly": [1, -1],
                "m_Posx": [118.0, -1.0],
                "m_Posy": [273.0, -1.0],
                "m_Posz": [303.0, -1.0],
            }
        }
        self.sources = {
            301: {
                "m_LifeSkillType": 2,
                "m_Produce": 7100,
                "m_Radius": 3.0,
                "m_CostActiveValue": 10,
                "m_NeedSkillLevel": 1,
            }
        }
        self.recipes = {
            6200: {
                "m_BelongTypeID": 11,
                "m_MaterialID": 7100,
                "m_MaterialNum": 5,
                "m_CostActiveValue": 5,
                "m_NeedSkillLevel": 1,
            }
        }
        self.role = {"starting_vigor": 20, "min_role_level": 17, "gather_level": 1, "cooking_level": 1}

    def profile(self, index, **options):
        return craft_profile(
            self.tables,
            self.positions,
            self.sources,
            self.recipes,
            position_id=7,
            index=index,
            recipe_id=6200,
            role=self.role,
            **options,
        )

    def test_reads_celestial_vale_position_and_original_amounts_from_two_sources(self):
        profile = self.profile(0)
        self.assertEqual(
            profile,
            self.role
            | {
                "source": {
                    "scene_class": 93,
                    "pos_id": 7,
                    "index": 0,
                    "position": [118.0, 273.0, 303.0],
                    "radius": 3.0,
                    "item_id": 7100,
                    "quantity": 10,
                    "vigor": 10,
                    "skill_level": 1,
                },
                "recipe": {
                    "item_id": 6200,
                    "quantity": 50,
                    "material_id": 7100,
                    "material_quantity": 5,
                    "vigor": 5,
                    "skill_level": 1,
                },
            },
        )

    def test_rejects_an_inactive_point(self):
        with self.assertRaisesRegex(ValueError, "active point"):
            self.profile(1)

    def test_selects_rich_amount_from_the_same_gather_row(self):
        (self.tables / "Gather_JD.txt").write_text("Id\tNormalProNum\tRichProNum\n301\t10\t20\n", encoding="utf-8")
        ordinary = self.profile(0)
        rich = self.profile(0, rich=True)
        self.assertEqual(rich, ordinary | {"source": ordinary["source"] | {"rich": True, "quantity": 20}})

    def test_rejects_a_recipe_that_uses_different_material(self):
        self.recipes[6200]["m_MaterialID"] = 7200
        with self.assertRaisesRegex(ValueError, "gathered material"):
            self.profile(0)

    def test_imports_byproducts_only_for_opted_in_recipes(self):
        (self.tables / "LifeSkillMaking_JD.txt").write_text(
            "Id\tProductNum\tConcomitantChance\tConconmitantID\tConcomitantNum\n"
            "6002\t5\t0.5\t7302\t1\n6200\t50\t0.5\t7300\t1\n",
            encoding="utf-8",
        )
        for recipe_id, skill_type, material, byproduct in ((6002, 12, 7002, 7302), (6200, 11, 7100, 7300)):
            with self.subTest(recipe=recipe_id):
                self.sources[301]["m_Produce"] = material
                self.recipes[recipe_id] = self.recipes[6200] | {
                    "m_BelongTypeID": skill_type,
                    "m_MaterialID": material,
                    "m_ConconmitantID": byproduct,
                }
                options = {"position_id": 7, "index": 0, "recipe_id": recipe_id, "role": self.role}
                ordinary = craft_profile(self.tables, self.positions, self.sources, self.recipes, **options)
                self.assertNotIn("byproduct", ordinary["recipe"])
                opted_in = craft_profile(
                    self.tables, self.positions, self.sources, self.recipes, include_recipe_byproduct=True, **options
                )
                self.assertEqual(opted_in["recipe"]["byproduct"], {"item_id": byproduct, "quantity": 1, "chance": 0.5})

    def test_rejects_invalid_byproduct_profiles(self):
        config = self.profile(0)
        bag = parse_bag(
            {"slots": 3, "items": {str(item): {"max_stack": 9999, "bound": False} for item in (7100, 6200, 7300)}}
        )
        for wrong_fields in (
            {"chance": -0.5},
            {"chance": 50},
            {"chance": float("nan")},
            {"chance": True},
            {"item_id": 7302},
        ):
            with self.subTest(wrong_fields=wrong_fields):
                config["recipe"]["byproduct"] = {"item_id": 7300, "quantity": 1, "chance": 0.5} | wrong_fields
                with self.assertRaisesRegex(ValueError, "byproduct"):
                    parse_craft(config, bag)

    def test_reads_rank_requirements_for_supported_skills(self):
        rows = {
            2001: {"m_NeedPlayerLevel": 17, "m_CostContribute": 1, "m_CostSilver": 1000},
            11002: {"m_NeedPlayerLevel": 17, "m_CostContribute": 2, "m_CostSilver": 1500},
            10001: {"m_NeedPlayerLevel": 17, "m_CostContribute": 2, "m_CostSilver": 1500},
        }
        self.assertEqual(
            rank_profile(rows, 3),
            {
                "starting_contribution": 3,
                "rows": {
                    "2001": {"player_level": 17, "contribution": 1, "silver": 1000},
                    "11002": {"player_level": 17, "contribution": 2, "silver": 1500},
                },
            },
        )

    def test_selects_potion_recipe_type_and_its_rank_costs(self):
        (self.tables / "Gather_JD.txt").write_text("Id\tNormalProNum\n201\t10\n", encoding="utf-8")
        (self.tables / "LifeSkillMaking_JD.txt").write_text("Id\tProductNum\n6000\t5\n", encoding="utf-8")
        point = self.positions[7] | {
            "m_GatherId": 201,
            "m_Posx": [256.0, -1.0],
            "m_Posy": [300.0, -1.0],
            "m_Posz": [280.0, -1.0],
        }
        sources = {201: self.sources[301] | {"m_Produce": 7000}}
        self.recipes[6000] = self.recipes[6200] | {"m_BelongTypeID": 12, "m_MaterialID": 7000}
        profile = craft_profile(
            self.tables, {4: point}, sources, self.recipes, position_id=4, index=0, recipe_id=6000, role=self.role
        )
        self.assertEqual(
            profile["recipe"],
            {
                "item_id": 6000,
                "quantity": 5,
                "material_id": 7000,
                "material_quantity": 5,
                "vigor": 5,
                "skill_level": 1,
                "skill_type": 12,
            },
        )
        row = {"m_NeedPlayerLevel": 17, "m_CostContribute": 1, "m_CostSilver": 1000}
        ranks = rank_profile({2001: row, 11001: row, 12001: row}, 1, recipe_skill=profile["recipe"]["skill_type"])
        self.assertEqual(set(ranks["rows"]), {"2001", "12001"})
