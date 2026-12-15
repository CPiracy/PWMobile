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
