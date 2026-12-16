"""Check generation against the combat profile consumed by the server."""

import io
import unittest

from prepare_loot import generate, read_models

from pwm.game.global_combat import parse_combat
from pwm.game.global_game import Scene, SceneNpc


def pool(item):
    return {"entries": [{"item_id": item, "quantity": 2, "weight": 3}], "no_drop_weight": 7}


class PrepareLootTest(unittest.TestCase):
    def setUp(self):
        self.scene = Scene(
            592,
            (0, 0, 0),
            npcs=tuple(
                SceneNpc(i, data, (1, 0, 0), 1, 2)
                for i, data in [(6667, 22964), (6671, 22965), (6700, 30000), (6800, 30001)]
            ),
        )
        self.base = {
            "attacks": [
                {"profession": 1, "skill_id": 500, "min_level": 1, "damage": 1, "radius": 3, "cooldown_ms": 1000}
            ],
            "targets": [
                {"scene_class": 592, "server_id": npc.server_id, "hp": 1, "shared_respawn_ms": 60000}
                for npc in self.scene.npcs
            ],
        }
        self.models = read_models(
            io.StringIO(
                "Id\tLevel\tNpcType\tDropItemNormalId\nINT\tINT\tINT\tINT\n#meta\n"
                "22964\t1\t0\t22000\n22965\t2\t0\t22000\n"
                "30000\t5\t0\t22001\n30001\t5\t2\t23000\n"
            )
        )
        self.rules = {"bands": {"0": {"1": pool(10), "5": pool(11)}, "2": {"1": pool(99)}}}

    def build(self):
        return generate(self.base, {592: self.scene}, self.models, self.rules)

    def test_shared_id_level_and_boss_use_server_format(self):
        result = self.build()
        self.assertEqual(self.build(), result)
        self.assertNotIn("victory_drop_pools", self.base)
        self.assertEqual(result["victory_drop_pools"], {"22000": pool(10), "22001": pool(11), "23000": pool(99)})
        _, targets, _ = parse_combat(result, {592: self.scene}, {})
        self.assertIs(targets[592, 6667].victory_drop_pool, targets[592, 6671].victory_drop_pool)

    def test_override_resolves_conflicting_estimates(self):
        self.models[22965] = (22000, 0, 5)
        with self.assertRaisesRegex(ValueError, "22000"):
            self.build()
        self.rules["overrides"] = {"22000": pool(77)}
        self.assertEqual(self.build()["victory_drop_pools"]["22000"], pool(77))

    def test_no_drop_and_existing_rewards_are_preserved(self):
        self.models[22965] = (-1, 0, 1)
        self.base["targets"][0]["victory_drop"] = {"item_id": 101, "quantity": 1}
        result = self.build()
        self.assertNotIn("22000", result["victory_drop_pools"])
        self.assertEqual(result["targets"][:2], self.base["targets"][:2])

    def test_missing_model_and_missing_band_are_errors(self):
        del self.rules["bands"]["2"]
        with self.assertRaisesRegex(ValueError, "23000"):
            self.build()
        del self.models[22964]
        with self.assertRaisesRegex(ValueError, "22964"):
            self.build()

    def test_boss_can_have_its_own_list_even_when_base_list_is_shared(self):
        self.models[30001] = (22000, 0, 1)
        self.rules.update({"boss_pools": {"30001": 55000}, "overrides": {"55000": pool(70) | {"rolls": 3}}})
        result = self.build()
        _, targets, _ = parse_combat(result, {592: self.scene}, {})
        self.assertEqual(targets[592, 6800].victory_drop_pool.rolls, 3)
        self.assertEqual(targets[592, 6667].victory_drop_pool.rolls, 1)
        del self.rules["overrides"]["55000"]
        with self.assertRaisesRegex(ValueError, "55000"):
            self.build()
