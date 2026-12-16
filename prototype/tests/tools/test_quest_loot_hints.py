"""Keep quest text evidence separate from verified loot sources."""

import unittest

from quest_loot_hints import hints


class QuestLootHintsTest(unittest.TestCase):
    def setUp(self):
        self.base = {321: {"LogicType": "6", "LogicID0": "7", "LogicID1": "-1", "LogicID2": "-1"}}
        self.text = {
            321: {
                "MainUIDec": "Collect a leaf.",
                "TraceText0": "Leaf",
                "ProgressText0": "{0}{1}/4",
                "TarNpcDataID0": "6191",
            }
        }
        self.base[321]["Desc"] = "shared"
        self.loot = {7: {"m_NpcDateID": 6191}}

    def check(self, names):
        return list(hints(self.base, self.text, self.loot, names, {"shared": [42, 44]}))

    def test_exact_name_and_quantity_are_hints_only(self):
        self.assertEqual(
            self.check({"leaf": [42]}),
            [
                {
                    "quest": 321,
                    "objective": 0,
                    "npc": 6191,
                    "target": "match",
                    "count": 4,
                    "note_candidates": [42, 44],
                    "candidates": [42],
                    "evidence": "objective",
                }
            ],
        )

    def test_ambiguous_names_and_different_targets_are_not_resolved(self):
        self.text[321].update(TarNpcDataID0="23", ProgressText0="", TraceText0="Gather both")
        (row,) = self.check({"leaf": [42, 43], "lea": [11]})
        self.assertEqual(
            (row["target"], row["candidates"], row["count"], row["evidence"]), ("conflict", [42, 43], None, "mention")
        )

    def test_unmatched_targets_and_missing_items_stay_visible(self):
        self.loot.clear()
        (row,) = self.check({})
        self.assertEqual((row["target"], row["npc"], row["candidates"], row["evidence"]), ("unknown", None, [], "none"))
        self.assertEqual(row["note_candidates"], [42, 44])
        self.base[321]["LogicType"] = "3"
        self.assertEqual(self.check({"leaf": [42]}), [])
