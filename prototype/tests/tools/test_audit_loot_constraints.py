"""Regression for mutually exclusive mission rewards used together."""

import json
import tempfile
import unittest
from pathlib import Path

from audit_loot import report
from loot_demand import group_demand


class LootConstraintsTest(unittest.TestCase):
    def audit_exchange(self, extra=(), *, mutual=True, copy=True):
        quests = [
            {
                "scene_class": 11,
                "mission_id": mission,
                "prerequisite_id": None,
                "npc": {"data_id": 602, "position": [0, 0, 0], "radius": 2},
                "action": {
                    "copy_scene": {
                        "scene_class": mission,
                        "min_level": 30,
                        "profession": 3,
                        "excluded_missions": [other] if mutual or mission == 101 else [],
                    }
                },
                "items": [{"item_id": item, "quantity": 1}],
            }
            for mission, other, item in ((101, 102, 1), (102, 101, 2))
        ]
        if not copy:
            for quest in quests:
                exclusions = quest["action"]["copy_scene"]["excluded_missions"]
                quest.update(action={"complete_on_accept": True}, excluded_missions=exclusions)
        manifest = {
            "catalog": {"1": "First", "2": "Second", "3": "Exchange reward", "4": "Sample"},
            "available_targets": [],
            "available_missions": [101, 102],
            "profession": 3,
            "level": 30,
            "sources": [{"name": "Exchange", "item_id": 3, "requires": [1, 2]}, *extra],
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            report({"targets": []}, manifest, output, missions=quests)
            rows = {row["item_id"]: row for row in json.loads(output.read_text(encoding="utf-8"))}
        return rows

    def test_exclusive_mission_rewards_cannot_jointly_fund_a_source(self):
        rows = self.audit_exchange()
        self.assertEqual(rows[1]["status"], "reachable")
        self.assertEqual(rows[2]["status"], "reachable")
        self.assertEqual(rows[3]["status"], "missing")
        self.assertIn("incompatible", rows[3]["reason"])
        groups = group_demand(list(rows.values()), {}, {"7": {"material": 3}})
        self.assertEqual(groups["incompatible"][0]["item_id"], 3)

    def test_late_alternative_path_can_supply_the_first_material(self):
        rows = self.audit_exchange(
            [{"name": "Trade", "item_id": 1, "requires": [4]}, {"name": "Free sample", "item_id": 4}]
        )
        self.assertEqual(rows[3]["status"], "reachable")
        self.assertIn("Free sample", rows[3]["reason"])
        self.assertNotIn("Mission 101", rows[3]["reason"])

    def test_one_way_restriction_can_be_satisfied_by_ordering(self):
        self.assertEqual(self.audit_exchange(mutual=False)[3]["status"], "reachable")

    def test_regular_mission_exclusions_are_reflected_in_the_resource_audit(self):
        """Keep two exclusive ordinary quest rewards from financing one exchange."""
        rows = self.audit_exchange(copy=False)
        self.assertEqual((rows[1]["status"], rows[2]["status"]), ("reachable", "reachable"))
        self.assertIn("incompatible", rows[3]["reason"])
