"""Tests for acquiring catalog items through configured sources."""

import unittest

from loot_reachability import audit


class LootReachabilityTest(unittest.TestCase):
    def test_closes_exchange_chain_and_accepts_any_source(self):
        """Find a chain with multiple prerequisites in reverse source order."""
        catalog = {40: "Etched blade", 30: "Guild seal", 20: "Copper ingot", 10: "Copper ore"}
        sources = [
            {"name": "Guild quartermaster", "item_id": 40, "requires": [20, 30]},
            {"name": "Smelter", "item_id": 20, "requires": [10]},
            {"name": "Closed warehouse", "item_id": 10, "available": False},
            {"name": "Mine contract", "item_id": 10},
            {"name": "Market vendor", "item_id": 30},
        ]

        report = audit(catalog, sources, {})

        self.assertEqual(
            [(row["item_id"], row["name"], row["status"]) for row in report],
            [
                (10, "Copper ore", "reachable"),
                (20, "Copper ingot", "reachable"),
                (30, "Guild seal", "reachable"),
                (40, "Etched blade", "reachable"),
            ],
        )
        for name in ("Mine contract", "Smelter", "Market vendor", "Guild quartermaster"):
            self.assertIn(name, report[-1]["reason"])

    def test_reports_sources_stopped_by_chance_or_availability(self):
        """Give a reason when every configured source is unusable."""
        catalog = {10: "Copper ore", 20: "Guild seal"}
        sources = [
            {"name": "Empty boulder", "item_id": 10, "weight": 0},
            {"name": "Closed warehouse", "item_id": 10, "available": False},
            {"name": "Guild quartermaster", "item_id": 20, "requires": [10]},
        ]

        ore, seal = audit(catalog, sources, {})

        self.assertEqual((ore["status"], seal["status"]), ("missing", "missing"))
        self.assertIn("Empty boulder", ore["reason"])
        self.assertIn("Closed warehouse", ore["reason"])
        self.assertIn("10", seal["reason"])

    def test_requires_an_entry_to_a_cycle(self):
        """Allow cyclic exchanges only after a starter source becomes reachable."""
        catalog = {10: "Guild seal", 20: "Guild mark"}
        exchanges = [
            {"name": "Seal exchange", "item_id": 10, "requires": [20]},
            {"name": "Mark exchange", "item_id": 20, "requires": [10]},
        ]
        for starter, expected in [
            ([], ["missing", "missing"]),
            ([{"name": "Guild introduction", "item_id": 10}], ["reachable", "reachable"]),
        ]:
            with self.subTest(starter=starter):
                self.assertEqual(
                    [row["status"] for row in audit(catalog, exchanges + starter, {})],
                    expected,
                )

    def test_requires_explicit_exclusion_reasons(self):
        """Report justified exclusions and keep other gaps visible."""
        catalog = {
            10: "Tool marker",
            20: "Unused emblem",
            30: "Unlisted parcel",
            40: "Guild seal",
            50: "Guild blade",
        }
        sources = [
            {"name": "Guild introduction", "item_id": 40},
            {"name": "Seal exchange", "item_id": 50, "requires": [10, 40]},
        ]

        report = audit(catalog, sources, {10: "Internal marker", 20: " ", 40: "Old exemption"})

        self.assertEqual(
            [row["status"] for row in report],
            ["excluded", "missing", "missing", "reachable", "missing"],
        )
        self.assertEqual(report[0]["reason"], "Internal marker")
        self.assertIn("10", report[4]["reason"])


if __name__ == "__main__":
    unittest.main()
