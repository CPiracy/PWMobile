"""Regression tests for the offline request coverage inventory."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from global_inventory import is_backpack_sort
from command_coverage import client_commands, dispatch_sites, inventory, literal_sends


class CommandCoverageTest(unittest.TestCase):
    def test_inventory_preserves_unmatched_ids_and_separates_evidence(self):
        """Keep unknown IDs, response fixtures and request dispatch distinct."""
        dump = """
public const MessageID PACKETID_CG_SORT = 101;
public const MessageID PACKETID_CG_OTHER = 102;
public const MessageID PACKETID_GC_SYNC = 103;
public class CG_SORT_PAK : ProtoPacket // wrapper
public class CG_SORT // data
{
    private bool m_isHave_type;
    private int m_type;
    private List<int> m_categories;
}
public class CG_UNKNOWN_PAK : ProtoPacket // wrapper
"""
        commands = client_commands(dump)
        rows = {r["name"]: r for r in inventory(commands, {101: 12}, {102: ["test.py:1"]}, {
            "101": {"direction": "server_to_client", "message": "Sync"},
            "102": {"direction": "client_to_server", "message": "Other"},
        })}
        self.assertEqual(set(rows), {"CG_SORT", "CG_OTHER", "CG_UNKNOWN"})
        self.assertEqual(rows["CG_SORT"]["fields"], ["int type", "List<int> categories"])
        self.assertEqual(rows["CG_SORT"]["dispatch_line"], 12)
        self.assertIsNone(rows["CG_SORT"]["fixture"])
        self.assertIsNone(rows["CG_UNKNOWN"]["id"])
        self.assertIsNone(rows["CG_OTHER"]["dispatch_line"])
        self.assertEqual(rows["CG_OTHER"]["fixture"], "Other")
        self.assertTrue(rows["CG_OTHER"]["test_send"])

    def test_dispatch_includes_named_groups_without_counting_other_fields(self):
        """Recognize request comparisons and keep group membership explicit."""
        source = """def dispatch(message):
    if message == SORT or message in (mod.USE, 103):
        pass
    if message in GROUP and price == 105:
        pass
"""
        names = dict(SORT=101, mod=SimpleNamespace(USE=102), GROUP={104: ()})
        self.assertEqual(dispatch_sites(source, names), {101: 2, 102: 2, 103: 2, 104: 4})

    def test_inventory_links_literal_sends_and_separates_variant_decisions(self):
        """Keep negative sends visible without claiming that the feature works."""
        with TemporaryDirectory() as root:
            path = Path(root) / "test_sort.py"
            path.write_text("def test_rejected():\n    client.send(10562, invalid)\n", encoding="utf-8")
            sends = literal_sends([path])
        commands = {"CG_SORT": (10562, True, []), "CG_NEW": (999, True, [])}
        fixtures = {"10562": {"direction": "client_to_server", "cases": {
            "normal": {}, "other": {}, "unknown": {},
        }}}
        variants = {"10562": {"issues": [2], "cases": {"normal": "local", "other": "rejected"}}}
        sort, new = inventory(commands, {}, sends, fixtures, variants)
        self.assertEqual(sort["test_sites"], ["test_sort.py:2"])
        self.assertEqual(sort["issues"], [2])
        self.assertEqual(sort["variants"], {"normal": "local", "other": "rejected", "unknown": "unchecked"})
        self.assertEqual(new["test_sites"], [])
        self.assertEqual(new["issues"], [])

    def test_stale_case_name_cannot_inflate_coverage(self):
        """Fail if a reviewed example disappears from the fixture set."""
        with self.assertRaisesRegex(ValueError, "10562"):
            list(inventory({"CG_SORT": (10562, True, [])}, {}, {}, {},
                           {"10562": {"issues": [2], "cases": {"renamed": "local"}}}))

    def test_sort_reviews_match_server_request_filter(self):
        """Flag changes to accepted sort options for a new gameplay review."""
        root = Path(__file__).parent / "protocol"
        packets = json.loads((root / "global_17990_payloads.json").read_text(encoding="utf-8"))
        reviews = json.loads((root / "global_17990_reviews.json").read_text(encoding="utf-8"))
        for name, result in reviews["10562"]["cases"].items():
            with self.subTest(name=name):
                body = packets["10562"]["cases"][name]["body_hex"]
                self.assertEqual(is_backpack_sort(bytes.fromhex(" ".join(body))), result != "rejected")
