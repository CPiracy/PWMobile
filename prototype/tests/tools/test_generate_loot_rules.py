"""Validate generated loot groups and their use in server combat profiles."""

import io
import json
import tempfile
import unittest
from pathlib import Path

from audit_loot import report
from generate_loot_rules import build_rules, render
from prepare_loot import generate, read_models, shared_pools

from pwm.game.global_combat import VictoryDropPool, parse_combat
from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_inventory import BagItem, BagProfile

ROOT = Path(__file__).resolve().parents[3] / "config" / "loot"
NPC = "Id\tLevel\tNpcType\tDropItemNormalId\tIsBoss\n"
ITEMS = "Id\tMinLevelRequire\tMaxStackSize\n6000\t1\t999\n6100\t1\t999\n6001\t25\t999\n6101\t25\t999\n2000\t7\t999\n"


class LootRulesTest(unittest.TestCase):
    def setUp(self):
        self.rows = ["22964\t1\t0\t22000\t0\n", "22965\t25\t2\t22000\t0\n", "30000\t25\t2\t72\t1\n"]
        self.policy = {
            "supplies": [[6000, 6100], [6001, 6101]],
            "bonuses": [{"item_id": 2000, "weight": 2, "boss_only": True}],
            "profiles": {
                "0": {"rolls": 1, "count_weights": [5, 5, 0, 0]},
                "boss": {"rolls": 2, "count_weights": [0, 1, 1, 1]},
            },
        }

    def build(self, rows):
        return build_rules(io.StringIO(NPC + "".join(rows)), io.StringIO(ITEMS), self.policy)

    def test_least_level_shared_pool_and_explicit_boss(self):
        rules = self.build(self.rows)
        self.assertEqual(render(rules), render(self.build(reversed(self.rows))))
        pools = shared_pools(json.loads(render(rules)))
        self.assertEqual([e["item_id"] for e in pools["22000"]["entries"]], [6000, 6100])
        self.assertEqual([e["item_id"] for e in pools["72"]["entries"]], [6001, 6101, 2000])
        self.assertTrue(pools["72"]["entries"][-1]["first_roll_only"])
        models = read_models(io.StringIO(NPC + "".join(self.rows)))
        scene = Scene(592, (0, 0, 0), npcs=tuple(SceneNpc(i, i, (1, 0, 0), 1, 2) for i in models))
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": 501, "min_level": 1, "damage": 1, "radius": 3, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": 592, "server_id": i, "hp": 1, "shared_respawn_ms": 100} for i in models],
        }
        _, targets, _ = parse_combat(generate(combat, {592: scene}, models, rules), {592: scene}, {})
        self.assertIs(targets[592, 22964].victory_drop_pool, targets[592, 22965].victory_drop_pool)
        self.assertEqual(targets[592, 30000].victory_drop_pool.rolls, 2)

    def test_cannot_mix_boss_privileges_or_unknown_rewards(self):
        with self.assertRaisesRegex(ValueError, "22000"):
            self.build(self.rows + ["30001\t1\t2\t22000\t1\n"])
        self.policy["bonuses"][0]["item_id"] = 99999
        with self.assertRaisesRegex(ValueError, "99999"):
            self.build(self.rows)

    def test_checked_in_pool_groups_are_disjoint_and_loadable(self):
        rules = json.loads((ROOT / "estimated.json").read_text(encoding="utf-8"))
        pools = shared_pools(rules)
        self.assertEqual(len(pools), 410)
        self.assertEqual(pools["22000"]["rolls"], 1)
        for definition in pools.values():
            VictoryDropPool.parse(definition)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            shared_pools({"groups": rules["groups"] * 2})

    def test_group_without_pool_ids_is_rejected(self):
        rules = json.loads((ROOT / "estimated.json").read_text(encoding="utf-8"))
        rules["groups"][0]["ids"] = []
        with self.assertRaisesRegex(ValueError, "Unreferenced loot group"):
            shared_pools(rules)

    def test_every_policy_reward_has_a_source_and_missing_sources_fail(self):
        policy = json.loads((ROOT / "policy.json").read_text(encoding="utf-8"))
        catalog = {
            str(item): f"Tier {tier} {kind}"
            for tier, pair in enumerate(policy["supplies"])
            for item, kind in zip(pair, ("HP", "MP"), strict=True)
        }
        for bonus in policy["bonuses"]:
            catalog[str(bonus["item_id"])] = f"Bonus {bonus['item_id']}"
        for rule in policy["estimated_materials"]:
            for item in rule["items"]:
                catalog[str(item)] = f"Estimated material {item}"
        pools = shared_pools(json.loads((ROOT / "estimated.json").read_text(encoding="utf-8")))
        self.assertEqual({str(entry["item_id"]) for pool in pools.values() for entry in pool["entries"]}, set(catalog))
        combat = {
            "victory_drop_pools": pools,
            "targets": [{"scene_class": 592, "server_id": int(key), "victory_drop_pool_id": int(key)} for key in pools],
        }
        manifest = {"catalog": catalog, "available_targets": [[592, int(key)] for key in pools]}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "sources.json"
            self.assertEqual(report(combat, manifest, output), 0)
            rows = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(len(rows), len(catalog))
            self.assertTrue(all(row["status"] == "reachable" for row in rows))
            manifest["available_targets"] = [[592, 22000]]
            self.assertEqual(report(combat, manifest, output), 1)
            rows = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual([row["item_id"] for row in rows if row["status"] == "reachable"], [6000, 6100])

    def test_estimated_material_uses_one_eligible_pool_and_preserves_crafting(self):
        """Check estimates enter through one reachable boss and feed Combine.

        Two bosses qualify at the same encounter level. A higher ID or
        distant starting position must not silently provide another source.
        """
        items = ITEMS.replace("\tMaxStackSize", "\tMaxStackSize\tClassID\tSubClassID")
        items = "\n".join(line if i == 0 else line + "\t4\t9" for i, line in enumerate(items.splitlines()))
        self.policy["estimated_materials"] = [
            {
                "item_class": [4, 9],
                "items": [8401],
                "target_profile": "boss",
                "target_level": 25,
                "weight": 4,
            }
        ]
        rows = self.rows + ["30001\t25\t2\t73\t1\n", "30002\t24\t2\t70\t1\n"]

        def rules(records):
            return build_rules(
                io.StringIO(NPC + "".join(records)), io.StringIO(items + "\n8401\t159\t999\t4\t9\n"), self.policy
            )

        generated = rules(rows)
        self.assertEqual(render(generated), render(rules(reversed(rows))))
        pools = shared_pools(generated)
        self.assertEqual(
            [key for key, pool in pools.items() if any(e["item_id"] == 8401 for e in pool["entries"])], ["72"]
        )
        self.assertEqual([e["item_id"] for e in pools["22000"]["entries"]], [6000, 6100])
        scene = Scene(592, (0, 0, 0), npcs=(SceneNpc(30000, 30000, (5, 0, 0), 1, 2),))
        combat = generate(
            {
                "attacks": [
                    {"profession": 1, "skill_id": 41, "min_level": 1, "damage": 1, "radius": 2, "cooldown_ms": 1000}
                ],
                "targets": [{"scene_class": 592, "server_id": 30000, "hp": 1, "shared_respawn_ms": 100}],
            },
            {592: scene},
            read_models(io.StringIO(NPC + "".join(rows))),
            generated,
        )
        manifest = {
            "catalog": {str(item): str(item) for item in (6001, 6101, 2000, 8401, 8402)},
            "profession": 1,
            "level": 25,
        }
        bag = BagProfile(2, {int(key): BagItem(10, False, pickup_bound=False) for key in manifest["catalog"]})
        combine = {"80": {"material": 8401, "quantity": 2, "product": 8402}}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "sources.json"
            for routes, expected in (([], 1), ([[[4, 0, 0]]], 0)):
                manifest["walk_routes"] = routes
                self.assertEqual(
                    report(combat, manifest, output, start_scene=scene, bag=bag, item_combine=combine), expected
                )
            reachable = {row["item_id"]: row for row in json.loads(output.read_text(encoding="utf-8"))}
            self.assertIn("pool 72", reachable[8401]["reason"])
            self.assertIn("Combine 80", reachable[8402]["reason"])
        self.policy["estimated_materials"][0]["item_class"] = [2, 9]
        with self.assertRaisesRegex(ValueError, "8401"):
            rules(rows)
        self.policy["estimated_materials"][0]["item_class"] = [4, 9]
        self.policy["estimated_materials"][0]["target_level"] = 26
        with self.assertRaisesRegex(ValueError, "26"):
            rules(rows)
