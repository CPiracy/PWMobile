"""Regression tests for the offline request coverage inventory."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from command_coverage import (
    client_commands,
    dispatch_sites,
    evidence_counts,
    inventory,
    literal_response_checks,
    literal_sends,
    validate_directions,
)
from protocol.examples import example_body

from pwm.game import global_auction
from pwm.game.global_combat import practice_skill_upgrade_argument
from pwm.game.global_homestead import requested_home_function
from pwm.game.global_inventory import backpack_sort_request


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
        rows = {
            r["name"]: r
            for r in inventory(
                commands,
                {101: 12},
                {102: ["test.py:1"]},
                {
                    "101": {"direction": "server_to_client", "message": "Sync"},
                    "102": {"direction": "client_to_server", "message": "Other"},
                },
            )
        }
        self.assertEqual(set(rows), {"CG_SORT", "CG_OTHER", "CG_UNKNOWN"})
        self.assertEqual(rows["CG_SORT"]["fields"], ["int type", "List<int> categories"])
        self.assertEqual(rows["CG_SORT"]["dispatch_line"], 12)
        self.assertIsNone(rows["CG_SORT"]["fixture"])
        self.assertIsNone(rows["CG_UNKNOWN"]["id"])
        self.assertIsNone(rows["CG_OTHER"]["dispatch_line"])
        self.assertEqual(rows["CG_OTHER"]["fixture"], "Other")
        self.assertTrue(rows["CG_OTHER"]["test_send"])

    def test_evidence_counts_keep_unreviewed_cases_and_optional_routes_separate(self):
        """A route, a fixture and a passing gameplay case are independent observations."""
        commands = {str(n): (n, True, []) for n in (11369, 12274, 12551, 10562, 998, 999)}
        fixtures = {
            str(n): {"direction": "client_to_server", "cases": {"one": {}, "two": {}}}
            for n in (11369, 12274, 12551, 10562)
        }
        reviews = {
            "11369": {"cases": {"one": "partial"}},
            "12551": {"cases": {"one": "local", "two": "local"}},
            "10562": {"cases": {"one": "rejected", "two": "partial"}},
        }
        rows = list(inventory(commands, {11369: 10, 10562: 15, 998: 16}, {}, fixtures, reviews))
        self.assertEqual(
            evidence_counts(rows),
            {
                "main": 3,
                "optional_only": 2,
                "no_dispatch_match": 1,
                "matched_without_cases": 1,
                "without_cases": 2,
                "reviewed_commands": 3,
                "commands_with_local_case": 1,
                "unchecked_cases": 3,
            },
        )

    def test_optional_guild_routes_do_not_inflate_default_dispatch_coverage(self):
        """Keep the optional guild handler separate even where both servers respond."""
        commands = {str(n): (n, True, []) for n in (11369, 12274, 12551, 10562)}
        rows = {r["id"]: r for r in inventory(commands, {11369: 10, 10562: 15}, {}, {})}
        for number in (11369, 12274, 12551):
            self.assertEqual(rows[number]["optional_handler"], "GuildAuthorityHandler")
        self.assertIsNone(rows[10562]["optional_handler"])
        self.assertEqual(rows[11369]["dispatch_line"], 10)
        self.assertIsNone(rows[12551]["dispatch_line"])
        self.assertIsNone(rows[12274]["dispatch_line"])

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
        fixtures = {
            "10562": {
                "direction": "client_to_server",
                "cases": {
                    "normal": {},
                    "other": {},
                    "unknown": {},
                },
            }
        }
        variants = {"10562": {"issues": [2], "cases": {"normal": "local", "other": "rejected"}}}
        sort, new = inventory(commands, {}, sends, fixtures, variants)
        self.assertEqual(sort["test_sites"], ["test_sort.py:2"])
        self.assertEqual(sort["issues"], [2])
        self.assertEqual(sort["variants"], {"normal": "local", "other": "rejected", "unknown": "unchecked"})
        self.assertEqual(new["test_sites"], [])
        self.assertEqual(new["issues"], [])

    def test_only_direct_matching_example_sends_link_to_cases(self):
        """Keep dynamic cases, unrelated helpers and mismatched numbers out of case evidence."""
        with TemporaryDirectory() as directory:
            path = Path(directory) / "test_sort.py"
            path.write_text(
                """def test_sort():
    client.send(10562, example_body(10562, "normal"))
    client.send(10562, example_body(10562, case))
    client.send(10562, example_body(999, "other"))
    client.send(10562, different(10562, "other"))
    client.send(number, example_body(10562, "other"))
""",
                encoding="utf-8",
            )
            examples = {}
            sends = literal_sends([path], examples)
        fixtures = {"10562": {"direction": "client_to_server", "cases": {"normal": {}, "other": {}}}}
        (row,) = inventory({"CG_SORT": (10562, True, [])}, {}, sends, fixtures, example_sites=examples)
        self.assertEqual(len(row["test_sites"]), 4)
        self.assertEqual(row["example_send_sites"], {"normal": ["test_sort.py:2"]})
        self.assertEqual(row["variants"]["normal"], "unchecked")

    def test_response_checks_require_the_same_literal_opcode_and_direct_payload(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "test_balances.py"
            path.write_text(
                """def test_balance(self):
    self.assertEqual(self.take_body(client, 12432), example_body(12432, "vitals"))
    self.assertEqual(self.take_body(client, 12432), example_body(10044, "season"))
    self.assertEqual(self.take_body(client, 12432), example_body(12432, name))
    self.assertEqual(self.take(client, 12432), example_body(12432, "decoded"))
    self.assertNotEqual(self.take_body(client, 12432), example_body(12432, "other"))
    self.assertEqual(self.take_body(client, opcode), example_body(12432, "variable"))
""",
                encoding="utf-8",
            )
            self.assertEqual(literal_response_checks([path]), {12432: {"vitals": ["test_balances.py:2"]}})

    def test_command_scope_is_independent_of_dispatch_and_examples(self):
        """Keep unassigned requests separate from intentionally excluded operations."""
        commands = {
            "CG_ENTRY": (101, True, []),
            "CG_DISABLED": (102, True, []),
            "CG_CHAT": (103, True, []),
            "CG_UNKNOWN": (104, True, []),
        }
        decisions = {
            "101": {"scope": "service", "criteria": ["11.1"]},
            "102": {"scope": "unavailable"},
            "103": {"scope": "deferred", "criteria": ["10.1", "10.3"]},
        }
        rows = list(inventory(commands, {102: 55}, {}, {}, decisions))
        self.assertEqual([r["scope"] for r in rows], ["service", "unavailable", "deferred", "unknown"])
        self.assertEqual(rows[1]["dispatch_line"], 55)
        self.assertEqual(rows[2]["issues"], [10])
        self.assertEqual(rows[2]["criteria"], ["10.1", "10.3"])
        for key, review in (
            ("109", {"scope": "service"}),
            ("101", {"scope": "invented"}),
            ("101", {"scope": "deferred", "criteria": ["10.0"]}),
        ):
            with self.subTest(key=key, review=review), self.assertRaisesRegex(ValueError, key):
                list(inventory(commands, {}, {}, {}, {key: review}))

    def test_client_observations_are_separate_from_server_outcomes(self):
        """Keep partial actions visible and reject orphaned client evidence."""
        commands = {"CG_FLOOR": (12933, True, [])}
        fixtures = {"12933": {"direction": "client_to_server", "cases": {"rankings": {}, "other": {}}}}
        link = "dungeon-coverage.md#вход-по-карточке-elemental-frenzy"
        review = {"cases": {"rankings": "partial", "other": "local"}, "client_observations": {"rankings": link}}
        (row,) = inventory(commands, {}, {}, fixtures, {"12933": review})
        self.assertEqual(row["client_observations"], {"rankings": link})
        self.assertEqual(row["variants"], {"rankings": "partial", "other": "local"})
        for evidence in (
            {"missing": link},
            {"rankings": ""},
            {"rankings": "absent.md#section"},
            {"rankings": "dungeon-coverage.md#missing"},
        ):
            with self.subTest(evidence=evidence), self.assertRaisesRegex(ValueError, "12933"):
                list(inventory(commands, {}, {}, fixtures, {"12933": review | {"client_observations": evidence}}))

    def test_stale_case_name_cannot_inflate_coverage(self):
        """Fail if a reviewed example disappears from the fixture set."""
        with self.assertRaisesRegex(ValueError, "10562"):
            list(
                inventory(
                    {"CG_SORT": (10562, True, [])},
                    {},
                    {},
                    {},
                    {"10562": {"issues": [2], "cases": {"renamed": "local"}}},
                )
            )

    def test_sort_reviews_match_server_request_filter(self):
        """Flag changes to accepted sort options for a new gameplay review."""
        root = Path(__file__).resolve().parents[3] / "experiments" / "protocol"
        packets = json.loads((root / "global_17990_payloads.json").read_text(encoding="utf-8"))
        reviews = json.loads((root / "global_17990_reviews.json").read_text(encoding="utf-8"))
        for name, result in reviews["10562"]["cases"].items():
            with self.subTest(name=name):
                body = packets["10562"]["cases"][name]["body_hex"]
                self.assertEqual(backpack_sort_request(bytes.fromhex(" ".join(body))) is not None, result != "rejected")

    def test_examples_reach_gameplay_decoders_with_the_expected_values(self):
        """Check exact decoded inputs independently of the configured character state."""
        self.assertEqual(practice_skill_upgrade_argument(example_body(11967, "tiger_maw_normal_form_synthetic")), 41101)
        self.assertEqual(
            requested_home_function(example_body(10984, "selected_hue_house_example")), (4294967297, 4294967313)
        )
        self.assertEqual(
            global_auction.arguments(global_auction.BUY, example_body(12500, "displayed_world_buyout")),
            {1: 1, 2: 1099511627777, 3: 30, 5: 78031},
        )

    def test_review_distinguishes_unrouted_examples_from_rejected_requests(self):
        """Revisit a missing route as soon as the server adds a dispatch site."""
        commands = {"CG_BOOK": (10053, True, [])}
        fixtures = {"10053": {"direction": "client_to_server", "cases": {"book": {}}}}
        reviews = {"10053": {"issues": [76], "cases": {"book": "unrouted"}}}
        (row,) = inventory(commands, {}, {}, fixtures, reviews)
        self.assertEqual(row["variants"], {"book": "unrouted"})
        with self.assertRaisesRegex(ValueError, "10053"):
            list(inventory(commands, {10053: 300}, {}, fixtures, reviews))

    def test_response_inventory_preserves_payload_shape_and_checks_direction(self):
        """Keep incoming packets separate from commands even for empty payloads."""
        listing = """
public const MessageID PACKETID_CG_ENTER = 101;
public const MessageID PACKETID_GC_DOORS = 102;
public class GC_DOORS_Handler // incoming client handler
public class GC_UNUSED_Handler // no packet ID
public class GC_DOORS // data
{
    private bool m_isHave_first;
    private Door m_first;
}
"""
        commands = client_commands(listing)
        responses = client_commands(listing, prefix="GC_")
        self.assertEqual(responses["GC_DOORS"], (102, True, ["Door first"]))
        self.assertEqual(responses["GC_UNUSED"], (None, True, None))
        fixtures = {"101": {"direction": "client_to_server"}, "102": {"direction": "server_to_client"}}
        validate_directions(commands, responses, fixtures)
        for number, direction in (
            ("101", "server_to_client"),
            ("102", "client_to_server"),
            ("999", "client_to_server"),
        ):
            with self.subTest(number=number), self.assertRaisesRegex(ValueError, number):
                validate_directions(commands, responses, {number: {"direction": direction}})
        with self.assertRaisesRegex(ValueError, "101"):
            validate_directions(commands, {"GC_ALIAS": (101, True, [])}, fixtures)
