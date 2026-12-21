import json
import sqlite3
import unittest
from base64 import b64encode
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from listeners import running_listeners
from test_local_accounts import OTHER_KEY, together
from test_local_world import TEST_KEY, request

from pwm.api.local_world import LocalWorldServer
from pwm.game.local_campaign import CONTENT

ACCOUNTS = {
    "leader": TEST_KEY,
    "member": OTHER_KEY,
    "candidate": "candidate-key-for-guild-tests-only",
    "outsider": "outsider-key-for-guild-tests-only",
}
ROUTE = "/world/guild"
STORAGE = "/world/guild/storage"
EMPTY = {"guild": None, "invitations": []}


class LocalGuildTest(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.database = directory / "guild.sqlite3"

    @contextmanager
    def serve(self):
        """Run the guild fixture and sign in its members.

        Yields:
            Control while the guild service is listening.
        """
        with LocalWorldServer(self.database, port=0, accounts=ACCOUNTS) as server:
            server.clock = lambda: 33_000
            self.port = server.server_port
            with running_listeners(server):
                self.tokens = {
                    name: self.call("POST", "/session", key, status=201)["token"] for name, key in ACCOUNTS.items()
                }
                yield

    def call(self, method, path, token=None, body=None, *, status=200):
        actual, response = request(self.port, method, path, token, body)
        self.assertEqual(actual, status, response)
        return response

    def enter(self, account, role=None):
        token = self.tokens[account]
        if role is None:
            role = self.call("POST", "/characters", token, {"name": account}, status=201)
        self.call("POST", "/world/enter", token, {"character_id": role["id"], "locale": "EN"})
        return role

    def guild(self, account):
        return self.call("GET", ROUTE, self.tokens[account])

    def act(self, account, action, *, status=200, **details):
        return self.call("POST", ROUTE, self.tokens[account], {"action": action, **details}, status=status)

    def storage(self, account, *, status=200):
        """Return the selected character's current guild storage response."""
        return self.call("GET", STORAGE, self.tokens[account], status=status)

    def storage_action(self, account, role, action, key, *, status=200):
        """Perform one guild storage action with a fixed request identifier."""
        return self.call(
            "POST",
            "/world/action",
            self.tokens[account],
            {
                "character_id": role["id"],
                "action": action,
                "target": "tonic",
                "request_id": key,
            },
            status=status,
        )

    def test_guild_pact_only_current_leaders_share_and_manage_the_same_pair(self):
        """Settle one concurrent proposal and keep stale actions out of the next pact."""
        with self.serve():
            roles = {account: self.enter(account) for account in ACCOUNTS}
            first = self.act("leader", "create", name="Aster Workshop")["guild"]["id"]
            second = self.act("candidate", "create", name="Birch Library")["guild"]["id"]
            self.act("outsider", "create", name="Cairn Studio")
            self.act("leader", "invite", target=roles["member"]["id"])
            self.act("member", "accept", guild_id=first)
            self.assertEqual(
                self.act("leader", "propose_pact", target=first, status=400), {"error": "guild_pact_self_target"}
            )
            outcomes = together(
                lambda: request(
                    self.port, "POST", ROUTE, self.tokens["leader"], {"action": "propose_pact", "target": second}
                ),
                lambda: request(
                    self.port, "POST", ROUTE, self.tokens["candidate"], {"action": "propose_pact", "target": first}
                ),
            )
            self.assertCountEqual([status for status, _ in outcomes], [200, 409])
            winner = next(response for status, response in outcomes if status == 200)
            (pending,) = winner["guild"]["pacts"]
            pact_id = pending["id"]
            self.assertEqual(pending["status"], "pending")
            self.assertEqual(pending["guild_ids"], [first, second])
            origin, recipient = ("leader", "candidate") if pending["proposed_by"] == first else ("candidate", "leader")
            for account in ("leader", "candidate", "member"):
                self.assertEqual(self.guild(account)["guild"]["pacts"], [pending])
            self.assertNotIn("pacts", self.guild("outsider")["guild"])
            self.assertEqual(
                self.act(origin, "accept_pact", target=pact_id, status=403), {"error": "guild_pact_recipient_required"}
            )
            self.assertEqual(
                self.act("member", "accept_pact", target=pact_id, status=403), {"error": "guild_leader_required"}
            )
            self.assertEqual(
                self.act("outsider", "end_pact", target=pact_id, status=404), {"error": "guild_pact_not_found"}
            )

        with self.serve():
            for account, role in roles.items():
                self.enter(account, role)
            self.assertEqual(self.guild(recipient)["guild"]["pacts"], [pending])
            active = pending | {"status": "active"}
            state = self.act(recipient, "accept_pact", target=pact_id)
            self.assertEqual(state["guild"]["pacts"], [active])
            self.assertEqual(
                self.act(recipient, "accept_pact", target=pact_id, status=409), {"error": "guild_pact_not_pending"}
            )
            self.assertEqual(
                self.act("member", "end_pact", target=pact_id, status=403), {"error": "guild_leader_required"}
            )
            self.assertEqual(
                self.act("outsider", "end_pact", target=pact_id, status=404), {"error": "guild_pact_not_found"}
            )
            for account in ("leader", "candidate", "member"):
                self.assertEqual(self.guild(account)["guild"]["pacts"], [active])

        with self.serve():
            for account, role in roles.items():
                self.enter(account, role)
            for account in ("leader", "candidate"):
                self.assertEqual(self.guild(account)["guild"]["pacts"], [active])
            self.act(recipient, "end_pact", target=pact_id)
            for account in ("leader", "candidate", "member"):
                self.assertNotIn("pacts", self.guild(account)["guild"])

            self.assertEqual(
                self.act(recipient, "end_pact", target=pact_id, status=404), {"error": "guild_pact_not_found"}
            )
            for account in ("leader", "candidate", "member"):
                self.assertNotIn("pacts", self.guild(account)["guild"])

        with self.serve():
            for account, role in roles.items():
                self.enter(account, role)
            for account in ("leader", "candidate", "member"):
                self.assertNotIn("pacts", self.guild(account)["guild"])
            self.assertEqual(
                self.act(recipient, "end_pact", target=pact_id, status=404), {"error": "guild_pact_not_found"}
            )
            (renewed,) = self.act("leader", "propose_pact", target=second)["guild"]["pacts"]
            self.assertNotEqual(renewed["id"], pact_id)
            self.assertEqual(
                self.act("candidate", "accept_pact", target=pact_id, status=404), {"error": "guild_pact_not_found"}
            )
            self.assertEqual(self.guild("leader")["guild"]["pacts"], [renewed])
            self.act("candidate", "leave")
            self.assertNotIn("pacts", self.guild("leader")["guild"])
            self.act("candidate", "create", name="New Birch Library")
            self.assertEqual(
                self.act("candidate", "accept_pact", target=renewed["id"], status=404),
                {"error": "guild_pact_not_found"},
            )

    def test_guild_conflict_is_shared_exclusive_and_stale_end_cannot_change_a_new_one(self):
        """Use accepted rosters and current leaders for one durable pair of guilds."""
        with self.serve():
            roles = {account: self.enter(account) for account in ACCOUNTS}
            first = self.act("leader", "create", name="Aster Workshop")["guild"]["id"]
            second = self.act("candidate", "create", name="Birch Library")["guild"]["id"]
            self.act("outsider", "create", name="Cairn Studio")
            self.act("leader", "invite", target=roles["member"]["id"])
            self.act("member", "accept", guild_id=first)
            self.assertEqual(
                self.act("member", "declare_conflict", target=second, status=403), {"error": "guild_leader_required"}
            )
            (conflict,) = self.act("leader", "declare_conflict", target=second)["guild"]["conflicts"]
            old_id = conflict["id"]
            self.assertEqual(
                conflict, {"id": old_id, "guild_ids": [first, second], "declared_by": first, "status": "active"}
            )
            for account in ("leader", "member", "candidate"):
                self.assertEqual(self.guild(account)["guild"]["conflicts"], [conflict])
            self.assertNotIn("conflicts", self.guild("outsider")["guild"])
            self.assertEqual(
                self.act("outsider", "end_conflict", target=old_id, status=404), {"error": "guild_conflict_not_found"}
            )
            self.assertEqual(
                self.act("member", "end_conflict", target=old_id, status=403), {"error": "guild_leader_required"}
            )
            self.assertEqual(
                self.act("candidate", "propose_pact", target=first, status=409), {"error": "guild_conflict_exists"}
            )
            self.assertEqual(
                self.act("candidate", "end_pact", target=old_id, status=404), {"error": "guild_pact_not_found"}
            )

        with self.serve():
            for account, role in roles.items():
                self.enter(account, role)
            self.assertEqual(self.guild("candidate")["guild"]["conflicts"], [conflict])
            self.act("candidate", "end_conflict", target=old_id)
            for account in ("leader", "member", "candidate"):
                self.assertNotIn("conflicts", self.guild(account)["guild"])
            (pact,) = self.act("candidate", "propose_pact", target=first)["guild"]["pacts"]
            self.act("leader", "accept_pact", target=pact["id"])
            self.assertEqual(
                self.act("leader", "declare_conflict", target=second, status=409), {"error": "guild_pact_exists"}
            )
            self.act("leader", "end_pact", target=pact["id"])
            (replacement,) = self.act("candidate", "declare_conflict", target=first)["guild"]["conflicts"]
            self.assertGreater(replacement["id"], old_id)
            self.assertEqual(
                self.act("leader", "end_conflict", target=old_id, status=404), {"error": "guild_conflict_not_found"}
            )
            self.assertEqual(self.guild("leader")["guild"]["conflicts"], [replacement])

    def test_guild_training_buys_one_personal_energy_rank(self):
        """Use campaign coins once and keep the rank with the character."""

        def action(account, name, key, target=None, *, status=200):
            """Send a campaign action with a fixed receipt identifier."""
            return self.call(
                "POST",
                "/world/action",
                self.tokens[account],
                {
                    "character_id": roles[account]["id"],
                    "request_id": key,
                    "action": name,
                    "target": target,
                },
                status=status,
            )

        def world(account):
            """Read the selected role's current campaign."""
            return self.call("GET", "/world/state", self.tokens[account])["campaign"]

        with self.serve():
            roles = {name: self.enter(name) for name in ("leader", "member", "outsider")}
            first = self.act("leader", "create", name="Workshop")["guild"]
            second = self.act("outsider", "create", name="Library")["guild"]
            self.act("leader", "invite", target=roles["member"]["id"])
            self.assertEqual(
                action("member", "guild_train", "train", status=403), {"error": "guild_membership_required"}
            )
            self.act("member", "accept", guild_id=first["id"])
            initial = action("member", "wait", "save-before-training")["campaign"]
            with closing(sqlite3.connect(self.database)) as database:
                previous = database.execute(
                    "SELECT state FROM campaign_state WHERE character_id = ?", (roles["member"]["id"],)
                ).fetchone()
            self.assertNotIn("guild_training_rank", json.loads(previous[0]))
            self.assertEqual((initial["guild_training_rank"], initial["max_energy"]), (0, 6))
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_training_receipt BEFORE INSERT ON campaign_requests
                    WHEN NEW.request_id = 'train'
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(action("member", "guild_train", "train", status=503), {"error": "storage_unavailable"})
            self.assertEqual(world("member"), initial)
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("DROP TRIGGER skip_training_receipt")
            trained = action("member", "guild_train", "train")
            self.assertEqual(action("member", "guild_train", "train"), trained)
            campaign = trained["campaign"]
            self.assertEqual((campaign["guild_training_rank"], campaign["coins"]), (1, initial["coins"] - 4))
            self.assertEqual((campaign["energy"], campaign["max_energy"]), (6, 7))
            self.assertEqual((campaign["health"], campaign["max_health"]), (initial["health"], initial["max_health"]))
            self.assertEqual(action("member", "guild_train", "over-cap", status=409), {"error": "guild_training_cap"})
            self.assertEqual(world("member"), campaign)
            self.assertEqual(action("member", "wait", "recover")["campaign"]["energy"], 7)
            self.assertEqual(action("member", "wait", "still-capped")["campaign"]["energy"], 7)
            self.assertEqual(action("leader", "wait", "untrained")["campaign"]["energy"], 6)

            for x in range(1, 4):
                action("leader", "move", f"lead-{x}", [x, 0, 0])
            action("leader", "travel", "lead-field", "field-path")
            spent = action("leader", "buy", "lead-potion", "tonic")["campaign"]
            self.assertEqual(spent["coins"], 2)
            self.assertEqual(
                action("leader", "guild_train", "cant-afford", status=409), {"error": "insufficient_coins"}
            )
            self.assertEqual(world("leader"), spent)

            self.act("member", "leave")
            self.assertEqual(
                action("member", "guild_train", "after-leave", status=403), {"error": "guild_membership_required"}
            )
            self.assertEqual(action("member", "guild_train", "train"), trained)
            self.act("outsider", "invite", target=roles["member"]["id"])
            self.act("member", "accept", guild_id=second["id"])
            before_restart = world("member")

        with self.serve():
            self.enter("member", roles["member"])
            self.assertEqual(world("member"), before_restart)
            self.assertEqual(action("member", "guild_train", "train"), trained)
            self.assertEqual(world("member"), before_restart)
            self.assertEqual(
                action("member", "guild_train", "new-guild-cap", status=409), {"error": "guild_training_cap"}
            )

    def campaign_action(self, account, role, action, key, target=None, *, status=200):
        """Send a campaign action with a fixed receipt identifier.

        Args:
            account: Test account whose session sends the action.
            role: Character selected by the account.
            action: Campaign action to perform.
            key: Unique campaign request identifier.
            target: Optional action-specific target.
            status: Expected HTTP status.

        Returns:
            The decoded action response.
        """
        return self.call(
            "POST",
            "/world/action",
            self.tokens[account],
            {
                "character_id": role["id"],
                "action": action,
                "target": target,
                "request_id": key,
            },
            status=status,
        )

    def test_training_direction_uses_the_authored_profile_and_preserves_old_saves(self):
        """Keep the original capacity until the character chooses another effect."""
        with patch.dict(CONTENT):
            CONTENT.pop("guild_training_directions", None)
            with self.serve():
                role = self.enter("leader")
                self.act("leader", "create", name="Workshop")
                self.campaign_action("leader", role, "guild_train", "rank-one")
                trained = self.campaign_action("leader", role, "wait", "fill-energy")["campaign"]
                self.assertEqual((trained["guild_training_rank"], trained["energy"], trained["max_energy"]), (1, 7, 7))
                self.assertNotIn("guild_training_direction", trained)
                with closing(sqlite3.connect(self.database)) as database:
                    (saved,) = database.execute(
                        "SELECT state FROM campaign_state WHERE character_id = ?", (role["id"],)
                    ).fetchone()
                self.assertNotIn("guild_training_direction", json.loads(saved))
                self.assertEqual(
                    self.campaign_action("leader", role, "guild_select_training", "disabled", "vitality", status=404),
                    {"error": "guild_training_direction_not_found"},
                )

        with self.serve():
            self.enter("leader", role)
            untrained = self.enter("member")
            catalog = self.call("GET", "/world/catalog", self.tokens["leader"])
            self.assertEqual(
                catalog["guild_training_directions"], {"endurance": "max_energy", "vitality": "max_health"}
            )
            world = self.call("GET", "/world/state", self.tokens["leader"])["campaign"]
            self.assertEqual(world, trained | {"guild_training_direction": "endurance"})
            for target, status, error in (
                (["endurance", "vitality"], 400, "invalid_target"),
                ("unlisted", 404, "guild_training_direction_not_found"),
            ):
                with self.subTest(target=target):
                    failure = self.campaign_action(
                        "leader", role, "guild_select_training", "invalid", target, status=status
                    )
                    self.assertEqual(failure, {"error": error})
            self.assertEqual(self.call("GET", "/world/state", self.tokens["leader"])["campaign"], world)
            self.assertEqual(
                self.campaign_action("member", untrained, "guild_select_training", "no-rank", "vitality", status=409),
                {"error": "guild_training_rank_required"},
            )

            receipt = self.campaign_action("leader", role, "guild_select_training", "switch", "vitality")
            selected = receipt["campaign"]
            self.assertEqual(
                selected,
                world
                | {
                    "guild_training_direction": "vitality",
                    "energy": 6,
                    "max_energy": 6,
                    "max_health": 13,
                    "state_version": world["state_version"] + 1,
                },
            )
            healed = self.campaign_action("leader", role, "use_item", "heal", "tonic")["campaign"]
            self.assertEqual(healed["health"], 13)
            self.act("leader", "leave")

        with self.serve():
            self.enter("leader", role)
            self.assertEqual(self.call("GET", "/world/state", self.tokens["leader"])["campaign"], healed)
            replayed = self.campaign_action("leader", role, "guild_select_training", "switch", "vitality")
            self.assertEqual(replayed, receipt)
            restored = self.campaign_action("leader", role, "guild_select_training", "restore", "endurance")["campaign"]
            self.assertEqual(
                restored,
                healed
                | {
                    "guild_training_direction": "endurance",
                    "health": 12,
                    "max_health": 12,
                    "max_energy": 7,
                    "state_version": healed["state_version"] + 1,
                },
            )

    def test_training_profile_switch_clamps_and_saves_without_refilling_resources(self):
        """Keep a trained role's current resources within the active profile."""
        with self.serve():
            role = self.enter("leader")
            self.act("leader", "create", name="Workshop")
            self.campaign_action("leader", role, "guild_train", "rank-one")
            self.campaign_action("leader", role, "guild_select_training", "switch", "vitality")
            healed = self.campaign_action("leader", role, "use_item", "heal", "tonic")["campaign"]
            self.assertEqual(
                (healed["health"], healed["max_health"], healed["energy"], healed["max_energy"]), (13, 13, 6, 6)
            )

        with patch.dict(CONTENT):
            CONTENT.pop("guild_training_directions")
            with self.serve():
                self.enter("leader", role)
                legacy = self.call("GET", "/world/state", self.tokens["leader"])["campaign"]
                self.assertEqual(
                    (legacy["health"], legacy["max_health"], legacy["energy"], legacy["max_energy"]), (12, 12, 6, 7)
                )
                self.assertEqual(legacy["state_version"], healed["state_version"] + 1)
                self.assertNotIn("guild_training_direction", legacy)
                self.enter("leader", role)
                self.assertEqual(self.call("GET", "/world/state", self.tokens["leader"])["campaign"], legacy)

        with self.serve():
            self.enter("leader", role)
            restored = self.call("GET", "/world/state", self.tokens["leader"])["campaign"]
            self.assertEqual(restored, healed | {"health": 12, "state_version": legacy["state_version"]})

    def test_upgraded_guild_training_refuses_insufficient_coins(self):
        """Keep the saved rank and coins when the upgraded training is unaffordable."""
        with self.serve():
            role = self.enter("leader")
            hall = self.act("leader", "create", name="Workshop")["guild"]
            initial = self.campaign_action("leader", role, "guild_train", "rank-one")["campaign"]
            self.assertEqual((initial["coins"], initial["guild_training_rank"]), (1, 1))
            profile = {"guild_training_rank_two": {"hall_ids": [hall["id"]], "cost": 2}}
            with patch.dict(CONTENT, profile):
                refusal = self.campaign_action("leader", role, "guild_train", "rank-two", status=409)
            self.assertEqual(refusal, {"error": "insufficient_coins"})
            self.assertEqual(self.call("GET", "/world/state", self.tokens["leader"])["campaign"], initial)

    def test_upgraded_guild_training_is_atomic_and_survives_moving_to_a_smaller_hall(self):
        """Buy a second rank only in the configured hall and retain its energy after moving."""

        def action(name, key, target=None, *, status=200):
            """Send a campaign action for the member under training.

            Args:
                name: Campaign action to perform.
                key: Fixed request identifier.
                target: Optional action-specific target.
                status: Expected HTTP status.

            Returns:
                The decoded action response.
            """
            return self.campaign_action("member", role, name, key, target, status=status)

        with self.serve():
            leader = self.enter("leader")
            role = self.enter("member")
            outsider = self.enter("outsider")
            upgraded = self.act("leader", "create", name="Workshop")["guild"]
            smaller = self.act("outsider", "create", name="Workshop")["guild"]
            self.act("leader", "invite", target=role["id"])
            self.act("member", "accept", guild_id=upgraded["id"])
            action("guild_train", "rank-one")
            action("talk", "meet-guide", "lab-guide")
            action("accept", "accept-log", "station-log")
            action("talk", "report-log", "lab-guide")
            before = action("turn_in", "finish-log", "station-log")["campaign"]
            self.assertEqual((before["coins"], before["guild_training_rank"], before["max_energy"]), (2, 1, 7))

        profile = {"guild_training_rank_two": {"hall_ids": [upgraded["id"]], "cost": 2}}
        with patch.dict(CONTENT, profile):
            with self.serve():
                self.enter("leader", leader)
                self.enter("member", role)
                self.enter("outsider", outsider)
                self.act("member", "leave")
                self.act("outsider", "invite", target=role["id"])
                self.act("member", "accept", guild_id=smaller["id"])
                self.assertEqual(
                    action("guild_train", "smaller-before-buying", status=409), {"error": "guild_training_cap"}
                )
                self.assertEqual(self.call("GET", "/world/state", self.tokens["member"])["campaign"], before)
                self.act("member", "leave")
                self.act("leader", "invite", target=role["id"])
                self.act("member", "accept", guild_id=upgraded["id"])
                with closing(sqlite3.connect(self.database)) as database:
                    database.execute("""
                        CREATE TRIGGER skip_second_training_receipt BEFORE INSERT ON campaign_requests
                        WHEN NEW.request_id = 'rank-two'
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                self.assertEqual(action("guild_train", "rank-two", status=503), {"error": "storage_unavailable"})
                self.assertEqual(self.call("GET", "/world/state", self.tokens["member"])["campaign"], before)
                with closing(sqlite3.connect(self.database)) as database:
                    database.execute("DROP TRIGGER skip_second_training_receipt")

                receipt = action("guild_train", "rank-two")
                trained = receipt["campaign"]
                self.assertEqual((trained["guild_training_rank"], trained["max_energy"], trained["coins"]), (2, 8, 0))
                self.assertEqual(trained["energy"], before["energy"])
                self.assertEqual(action("guild_train", "rank-two"), receipt)
                self.assertEqual(action("guild_train", "higher", status=409), {"error": "guild_training_cap"})
                selected = action("guild_select_training", "vitality", "vitality")["campaign"]
                self.assertEqual(
                    (
                        selected["guild_training_rank"],
                        selected["max_energy"],
                        selected["max_health"],
                        selected["coins"],
                    ),
                    (2, 6, 14, 0),
                )
                self.act("member", "leave")
                self.act("outsider", "invite", target=role["id"])
                self.act("member", "accept", guild_id=smaller["id"])

            with self.serve():
                self.enter("member", role)
                self.assertEqual(self.call("GET", "/world/state", self.tokens["member"])["campaign"], selected)
                self.assertEqual(action("guild_train", "rank-two"), receipt)
                self.assertEqual(action("guild_train", "smaller-hall", status=409), {"error": "guild_training_cap"})
                restored = action("guild_select_training", "endurance", "endurance")["campaign"]
                self.assertEqual(
                    restored,
                    selected
                    | {
                        "guild_training_direction": "endurance",
                        "max_energy": 8,
                        "max_health": 12,
                        "state_version": selected["state_version"] + 1,
                    },
                )
                action("wait", "recover")
                self.assertEqual(action("wait", "recover-cap")["campaign"]["energy"], 8)

    def test_guild_storage_scopes_supply_and_rechecks_access_before_replaying(self):
        """Keep supplies within the joined guild and settle one concurrent withdrawal."""
        with self.serve():
            roles = {name: self.enter(name) for name in ("leader", "member", "outsider")}
            first = self.act("leader", "create", name="Workshop")["guild"]
            second = self.act("outsider", "create", name="Library")["guild"]
            self.act("leader", "invite", target=roles["member"]["id"])
            denied = {"error": "guild_membership_required"}
            self.assertEqual(self.storage("member", status=403), denied)
            self.assertEqual(
                self.storage_action("member", roles["member"], "guild_deposit", "deposit", status=403), denied
            )

            self.act("member", "accept", guild_id=first["id"])
            member_stock = {"guild_id": first["id"], "item": "tonic", "quantity": 0, "can_withdraw": False}
            other_stock = {"guild_id": second["id"], "item": "tonic", "quantity": 0, "can_withdraw": True}
            self.assertEqual(self.storage("member"), member_stock)
            self.act("leader", "set_invite_permission", target=roles["member"]["id"], allowed=True)
            receipt = self.storage_action("member", roles["member"], "guild_deposit", "deposit")
            self.assertEqual(self.storage_action("member", roles["member"], "guild_deposit", "deposit"), receipt)
            self.assertEqual(
                (receipt["campaign"]["items"], receipt["guild_storage"]), ({}, member_stock | {"quantity": 1})
            )
            self.assertEqual(
                self.storage_action("member", roles["member"], "guild_withdraw", "withdraw", status=403),
                {"error": "guild_leader_required"},
            )
            self.assertEqual(self.storage("outsider"), other_stock)

            self.act("member", "leave")
            self.assertEqual(self.storage("member", status=403), denied)
            self.assertEqual(
                self.storage_action("member", roles["member"], "guild_deposit", "deposit", status=403), denied
            )
            self.act("outsider", "invite", target=roles["member"]["id"])
            self.act("member", "accept", guild_id=second["id"])
            self.assertEqual(self.storage("member"), other_stock | {"can_withdraw": False})
            self.assertEqual(
                self.storage_action("member", roles["member"], "guild_deposit", "deposit", status=409),
                {"error": "request_id_reused"},
            )
            self.assertEqual(self.act("leader", "leave", status=409), {"error": "guild_storage_not_empty"})
            leader_stock = member_stock | {"quantity": 1, "can_withdraw": True}
            self.assertEqual(self.storage("leader"), leader_stock)

        with self.serve():
            for name, role in roles.items():
                self.enter(name, role)
            self.assertEqual(self.storage("leader"), leader_stock)
            self.assertEqual(self.storage("outsider"), other_stock)
            responses = together(
                *(
                    lambda key=key: request(
                        self.port,
                        "POST",
                        "/world/action",
                        self.tokens["leader"],
                        {
                            "character_id": roles["leader"]["id"],
                            "action": "guild_withdraw",
                            "target": "tonic",
                            "request_id": key,
                        },
                    )
                    for key in ("first", "second")
                )
            )
            self.assertEqual(sorted(status for status, _ in responses), [200, 409])
            winner = next(body for status, body in responses if status == 200)
            refusal = next(body for status, body in responses if status == 409)
            self.assertEqual(refusal, {"error": "guild_storage_empty"})
            self.assertEqual(winner["campaign"]["items"], {"tonic": 2})
            self.assertEqual(self.storage("leader"), leader_stock | {"quantity": 0})

        with self.serve():
            self.enter("leader", roles["leader"])
            state = self.call("GET", "/world/state", self.tokens["leader"])
            self.assertEqual(state["campaign"]["items"], {"tonic": 2})
            self.assertEqual(self.act("leader", "leave"), EMPTY)

    def test_only_one_authorized_member_withdraws_the_last_guild_item(self):
        """Keep the last tonic with the winning member across a restart."""
        with self.serve():
            roles = {name: self.enter(name) for name in ("leader", "member")}
            guild_id = self.act("leader", "create", name="Workshop")["guild"]["id"]
            self.act("leader", "invite", target=roles["member"]["id"])
            self.act("member", "accept", guild_id=guild_id)
            self.act("leader", "set_withdraw_permission", target=roles["member"]["id"], allowed=True)
            self.storage_action("leader", roles["leader"], "guild_deposit", "last-item")

            outcomes = together(
                *(
                    lambda name=name: request(
                        self.port,
                        "POST",
                        "/world/action",
                        self.tokens[name],
                        {
                            "character_id": roles[name]["id"],
                            "action": "guild_withdraw",
                            "target": "tonic",
                            "request_id": f"race-{name}",
                        },
                    )
                    for name in roles
                )
            )
            self.assertCountEqual([status for status, _ in outcomes], [200, 409])
            self.assertEqual(next(body for status, body in outcomes if status == 409), {"error": "guild_storage_empty"})
            self.assertEqual(self.storage("leader")["quantity"], 0)

        with self.serve():
            for name, (status, _) in zip(roles, outcomes, strict=True):
                self.enter(name, roles[name])
                state = self.call("GET", "/world/state", self.tokens[name])
                expected = int(name == "member") + int(status == 200)
                self.assertEqual(state["campaign"]["items"].get("tonic", 0), expected)
                self.assertEqual(self.storage(name)["quantity"], 0)

    def test_guild_storage_uses_the_selected_role_within_one_account(self):
        """Keep the guild reserve and withdrawal receipt scoped to the entered role."""
        with self.serve():
            leader = self.enter("leader")
            token = self.tokens["leader"]
            alternate = self.call("POST", "/characters", token, {"name": "apprentice"}, status=201)
            guild = self.act("leader", "create", name="Workshop")["guild"]
            self.storage_action("leader", leader, "guild_deposit", "deposit")
            receipt = self.storage_action("leader", leader, "guild_withdraw", "withdraw")
            self.storage_action("leader", leader, "guild_deposit", "restock")

            self.enter("leader", alternate)
            denied = {"error": "guild_membership_required"}
            self.assertEqual(self.storage("leader", status=403), denied)
            self.assertEqual(self.storage_action("leader", alternate, "guild_withdraw", "withdraw", status=403), denied)
            self.assertEqual(
                self.storage_action("leader", leader, "guild_withdraw", "withdraw", status=409),
                {"error": "enter_world_first"},
            )
            self.assertEqual(self.call("GET", "/world/state", token)["campaign"]["items"], {"tonic": 1})

            self.enter("leader", leader)
            self.assertEqual(self.storage_action("leader", leader, "guild_withdraw", "withdraw"), receipt)
            self.assertEqual(
                self.storage("leader"),
                {
                    "guild_id": guild["id"],
                    "item": "tonic",
                    "quantity": 1,
                    "can_withdraw": True,
                },
            )
            self.assertEqual(self.call("GET", "/world/state", token)["campaign"]["items"], {})

    def test_withdrawal_during_revocation_keeps_exactly_one_copy_after_restart(self):
        """Allow either commit order while preserving stock and the final permission."""
        with self.serve():
            leader, member = self.enter("leader"), self.enter("member")
            guild_id = self.act("leader", "create", name="Workshop")["guild"]["id"]
            self.act("leader", "invite", target=member["id"])
            self.act("member", "accept", guild_id=guild_id)
            self.storage_action("leader", leader, "guild_deposit", "deposit")
            self.act("leader", "set_withdraw_permission", target=member["id"], allowed=True)
            _, (status, reply) = together(
                lambda: self.act("leader", "set_withdraw_permission", target=member["id"], allowed=False),
                lambda: request(
                    self.port,
                    "POST",
                    "/world/action",
                    self.tokens["member"],
                    {
                        "character_id": member["id"],
                        "action": "guild_withdraw",
                        "target": "tonic",
                        "request_id": "take",
                    },
                ),
            )
            self.assertIn(status, (200, 403))
            if status == 403:
                self.assertEqual(reply, {"error": "guild_leader_required"})

        with self.serve():
            self.enter("member", member)
            self.assertFalse(self.storage("member")["can_withdraw"])
            self.storage_action("member", member, "guild_withdraw", "take", status=403)
            withdrawn = int(status == 200)
            self.assertEqual(self.storage("member")["quantity"], 1 - withdrawn)
            state = self.call("GET", "/world/state", self.tokens["member"])
            self.assertEqual(state["campaign"]["items"], {"tonic": 1 + withdrawn})

    def test_leader_can_grant_and_revoke_withdrawal(self):
        """Authorize withdrawals by role and reject a replay after revocation."""
        with self.serve():
            leader = self.enter("leader")
            member = self.enter("member")
            candidate = self.enter("candidate")
            guild_id = self.act("leader", "create", name="Workshop")["guild"]["id"]
            self.act("leader", "invite", target=member["id"])
            self.act("leader", "invite", target=candidate["id"])
            grant = "set_withdraw_permission"
            denied = {"error": "guild_leader_required"}
            self.assertEqual(
                self.act("leader", grant, target=member["id"], allowed=True, status=404),
                {"error": "guild_member_not_found"},
            )
            self.act("member", "accept", guild_id=guild_id)
            self.act("candidate", "accept", guild_id=guild_id)
            self.assertEqual(self.act("member", grant, target=candidate["id"], allowed=True, status=403), denied)
            self.assertEqual(
                self.act("leader", grant, target=member["id"], allowed=1, status=400),
                {"error": "invalid_withdraw_permission"},
            )
            self.storage_action("leader", leader, "guild_deposit", "leader-deposit")
            self.storage_action("member", member, "guild_deposit", "member-deposit")
            self.act("leader", grant, target=member["id"], allowed=True)
            self.assertTrue(self.storage("member")["can_withdraw"])
            self.assertFalse(self.storage("candidate")["can_withdraw"])
            self.assertEqual(
                self.storage_action("candidate", member, "guild_withdraw", "foreign", status=409),
                {"error": "enter_world_first"},
            )

        with self.serve():
            self.enter("leader", leader)
            self.enter("member", member)
            receipt = self.storage_action("member", member, "guild_withdraw", "withdraw")
            self.assertEqual((receipt["campaign"]["items"], receipt["guild_storage"]["quantity"]), ({"tonic": 1}, 1))
            self.assertEqual(self.storage_action("member", member, "guild_withdraw", "withdraw"), receipt)
            self.act("leader", grant, target=member["id"], allowed=False)
            for key in ("withdraw", "fresh"):
                with self.subTest(key=key):
                    self.assertEqual(self.storage_action("member", member, "guild_withdraw", key, status=403), denied)
            self.assertEqual(self.call("GET", "/world/state", self.tokens["member"])["campaign"], receipt["campaign"])
            self.assertEqual(self.storage("member"), receipt["guild_storage"] | {"can_withdraw": False})
            self.assertTrue(self.storage("leader")["can_withdraw"])

    def test_private_roster_shows_withdrawal_grant_and_revocation_after_login(self):
        """Show effective withdrawal rights to accepted members of the guild."""
        grant = "set_withdraw_permission"
        with self.serve():
            roles = {account: self.enter(account) for account in ("leader", "member", "outsider")}
            leader = roles["leader"] | {"can_invite": True, "can_withdraw": True}
            ordinary = roles["member"] | {"can_invite": False, "can_withdraw": False}
            approved = ordinary | {"can_withdraw": True}
            guild = self.act("leader", "create", name="Workshop")["guild"]
            self.act("leader", "invite", target=ordinary["id"])
            self.assertIsNone(self.guild("member")["guild"])
            joined = self.act("member", "accept", guild_id=guild["id"])
            self.assertEqual(joined["guild"]["members"], [leader, ordinary])
            self.assertEqual(
                self.act("member", grant, target=ordinary["id"], allowed=True, status=403),
                {"error": "guild_leader_required"},
            )
            self.assertEqual(
                self.act("outsider", grant, target=ordinary["id"], allowed=True, status=409),
                {"error": "guild_membership_required"},
            )
            granted = self.act("leader", grant, target=ordinary["id"], allowed=True)
            self.assertEqual(granted["guild"]["members"], [leader, approved])
            self.assertEqual(self.guild("member"), granted)
            self.assertTrue(self.storage("member")["can_withdraw"])
            self.assertEqual(self.guild("outsider"), EMPTY)

        with self.serve():
            for account, role in roles.items():
                self.enter(account, role)
            self.assertEqual(self.guild("member"), granted)
            revoked = self.act("leader", grant, target=ordinary["id"], allowed=False)
            self.assertEqual(revoked["guild"]["members"], [leader, ordinary])
            self.assertEqual(self.guild("member"), revoked)
            self.assertFalse(self.storage("member")["can_withdraw"])

        with self.serve():
            for account, role in roles.items():
                self.enter(account, role)
            self.assertEqual(self.guild("leader"), revoked)
            self.assertEqual(self.guild("member"), revoked)
            self.assertEqual(self.guild("outsider"), EMPTY)

    def test_storage_office_and_personal_grant_are_independent_across_memberships(self):
        """Apply an office only to its current membership and keep personal grants separate."""
        with self.serve():
            leader = self.enter("leader")
            member = self.enter("member")
            target = member["id"]
            group = self.act("leader", "create", name="Workshop")["guild"]["id"]
            self.act("leader", "invite", target=target)
            self.act("leader", "set_storage_officer", target=target, assigned=True, status=404)
            self.act("member", "accept", guild_id=group)
            self.act("member", "set_storage_officer", target=target, assigned=True, status=403)
            self.act("leader", "set_storage_officer", target=target, assigned=1, status=400)
            self.act("leader", "set_storage_officer", target=target, assigned=True)
            self.storage_action("leader", leader, "guild_deposit", "stock")

        with self.serve():
            self.enter("leader", leader)
            self.enter("member", member)
            for viewer in ("leader", "member"):
                roster = self.guild(viewer)["guild"]["members"]
                (officer,) = [entry for entry in roster if entry.get("storage_officer")]
                self.assertEqual(officer["id"], target)
                self.assertTrue(officer["can_withdraw"])
            self.act("leader", "set_withdraw_permission", target=target, allowed=False)
            self.assertTrue(self.storage("member")["can_withdraw"])
            self.storage_action("member", member, "guild_withdraw", "first")
            self.act("leader", "set_withdraw_permission", target=target, allowed=True)
            self.act("leader", "set_storage_officer", target=target, assigned=False)
            self.assertTrue(self.storage("member")["can_withdraw"])
            self.act("leader", "set_withdraw_permission", target=target, allowed=False)
            self.assertFalse(self.storage("member")["can_withdraw"])
            self.act("leader", "set_storage_officer", target=target, assigned=True)
            self.act("member", "leave")
            self.act("leader", "invite", target=target)
            self.act("member", "accept", guild_id=group)
            self.assertFalse(self.storage("member")["can_withdraw"])
            self.assertFalse(any(row.get("storage_officer") for row in self.guild("leader")["guild"]["members"]))

    def test_withdrawal_permission_is_lost_on_leaving(self):
        """Recheck current membership before a fresh or repeated withdrawal after restart."""
        with self.serve():
            leader = self.enter("leader")
            member = self.enter("member")
            guild_id = self.act("leader", "create", name="Workshop")["guild"]["id"]
            self.act("leader", "invite", target=member["id"])
            self.act("member", "accept", guild_id=guild_id)
            self.act("leader", "set_withdraw_permission", target=member["id"], allowed=True)
            self.storage_action("leader", leader, "guild_deposit", "leader-stock")
            self.storage_action("member", member, "guild_deposit", "member-stock")
            receipt = self.storage_action("member", member, "guild_withdraw", "original")
            self.assertEqual(receipt["guild_storage"]["quantity"], 1)
            self.assertEqual(receipt["campaign"]["items"], {"tonic": 1})
            self.act("member", "leave")
            self.assertEqual(
                self.storage_action("member", member, "guild_withdraw", "left", status=403),
                {"error": "guild_membership_required"},
            )

        with self.serve():
            self.enter("leader", leader)
            self.enter("member", member)
            self.assertEqual(self.storage("member", status=403), {"error": "guild_membership_required"})
            for joined, error in ((False, "guild_membership_required"), (True, "guild_leader_required")):
                if joined:
                    self.act("leader", "invite", target=member["id"])
                    self.act("member", "accept", guild_id=guild_id)
                    self.assertFalse(self.storage("member")["can_withdraw"])
                for key in ("original", "fresh"):
                    with self.subTest(joined=joined, key=key):
                        result = self.storage_action("member", member, "guild_withdraw", key, status=403)
                        self.assertEqual(result, {"error": error})
                self.assertEqual(self.storage("leader")["quantity"], 1)
                state = self.call("GET", "/world/state", self.tokens["member"])
                self.assertEqual(state["campaign"]["items"], {"tonic": 1})

            self.act("leader", "set_withdraw_permission", target=member["id"], allowed=True)
            self.assertEqual(self.storage_action("member", member, "guild_withdraw", "original"), receipt)
            self.assertEqual(self.storage("leader")["quantity"], 1)
            result = self.storage_action("member", member, "guild_withdraw", "fresh")
            self.assertEqual(result["campaign"]["items"], {"tonic": 2})
            self.assertEqual(self.storage("leader")["quantity"], 0)

    def test_existing_guild_membership_defaults_to_no_withdrawal_permission(self):
        """Keep old members and invitation rights when adding withdrawal permissions."""
        with self.serve():
            leader = self.enter("leader")
            member = self.enter("member")
            guild_id = self.act("leader", "create", name="Workshop")["guild"]["id"]
            self.act("leader", "invite", target=member["id"])
            self.act("member", "accept", guild_id=guild_id)
            self.act("leader", "set_invite_permission", target=member["id"], allowed=True)
        with closing(sqlite3.connect(self.database)) as database, database:
            columns = {row[1] for row in database.execute("PRAGMA table_info(local_guild_relationships)")}
            for column in ("can_withdraw", "storage_officer"):
                if column in columns:
                    database.execute(f"ALTER TABLE local_guild_relationships DROP COLUMN {column}")

        with self.serve():
            self.enter("leader", leader)
            self.enter("member", member)
            self.assertTrue(self.guild("member")["guild"]["members"][1]["can_invite"])
            self.assertFalse(self.storage("member")["can_withdraw"])
            self.assertTrue(self.storage("leader")["can_withdraw"])
            self.act("leader", "set_withdraw_permission", target=member["id"], allowed=True)
            self.assertTrue(self.storage("member")["can_withdraw"])

    def test_guild_storage_rolls_back_when_a_required_write_is_skipped(self):
        """Restore the bag and reserve so the same action can be retried."""
        with self.serve():
            role = self.enter("leader")
            self.act("leader", "create", name="Workshop")
            for table in ("local_guild_storage", "campaign_state", "campaign_requests"):
                with self.subTest(table=table):
                    with closing(sqlite3.connect(self.database)) as database:
                        database.execute(f"""
                            CREATE TRIGGER skip_storage_write BEFORE INSERT ON {table}
                            BEGIN SELECT RAISE(IGNORE); END
                        """)
                    try:
                        self.assertEqual(
                            self.storage_action("leader", role, "guild_deposit", "retry", status=503),
                            {"error": "storage_unavailable"},
                        )
                        self.assertEqual(self.storage("leader")["quantity"], 0)
                        state = self.call("GET", "/world/state", self.tokens["leader"])
                        self.assertEqual(state["campaign"]["items"], {"tonic": 1})
                    finally:
                        with closing(sqlite3.connect(self.database)) as database:
                            database.execute("DROP TRIGGER skip_storage_write")
            result = self.storage_action("leader", role, "guild_deposit", "retry")
            self.assertEqual((result["campaign"]["items"], result["guild_storage"]["quantity"]), ({}, 1))

    def test_guild_signal_requires_current_membership_and_an_independent_opt_in(self):
        """Use a fresh opt-in for each admission and keep party signals separate."""
        path, group, party = "/world/guild/signal", "/world/party/signal", "/world/party"
        enable = {"enabled": True}
        empty = {"enabled": False, "samples": []}
        ready = empty | enable
        sample = {"samples": [128, 138, 148, 138, 128, 118, 108, 118] * 8}
        with patch("pwm.api.local_world.monotonic", return_value=2_000), self.serve():
            roles = {account: self.enter(account) for account in ACCOUNTS}
            guild_id = self.act("leader", "create", name="Aster Workshop")["guild"]["id"]
            self.act("outsider", "create", name="Cairn Studio")
            for account in ("member", "candidate"):
                self.act("leader", "invite", target=roles[account]["id"])
                self.call("POST", path, self.tokens[account], enable, status=403)
                self.act(account, "accept", guild_id=guild_id)
                self.assertEqual(self.call("POST", path, self.tokens[account], enable), ready)
            self.assertEqual(self.call("POST", path, self.tokens["member"], {"receive_only": True}), ready)
            self.assertEqual(self.call("POST", path, self.tokens["leader"], enable), ready)
            self.call("POST", path, self.tokens["leader"], sample, status=201)
            received = ready | {"samples": [sample | {"sender_id": roles["leader"]["id"]}]}
            for account in ("member", "candidate"):
                self.assertEqual(self.call("GET", path, self.tokens[account]), received)
            self.assertEqual(self.call("GET", path, self.tokens["outsider"]), empty)
            self.assertEqual(
                self.call("POST", path, self.tokens["member"], sample, status=409),
                {"error": "group_signal_receive_only"},
            )
            self.assertEqual(self.call("POST", path, self.tokens["member"], enable), received)
            self.call("POST", path, self.tokens["member"], sample, status=201)
            self.assertEqual(
                self.call("GET", path, self.tokens["leader"]),
                ready | {"samples": [sample | {"sender_id": roles["member"]["id"]}]},
            )

            self.act("member", "leave")
            self.assertEqual(
                self.call("GET", path, self.tokens["member"], status=403), {"error": "guild_membership_required"}
            )
            self.act("leader", "invite", target=roles["member"]["id"])
            self.act("member", "accept", guild_id=guild_id)
            self.assertEqual(self.call("GET", path, self.tokens["member"]), empty)
            self.assertEqual(self.call("POST", path, self.tokens["member"], enable), ready)
            self.assertEqual(self.call("GET", path, self.tokens["candidate"]), received)

            self.call(
                "POST",
                party,
                self.tokens["leader"],
                {"character_id": roles["leader"]["id"], "action": "invite", "target": roles["outsider"]["id"]},
            )
            (invitation,) = self.call("GET", party, self.tokens["outsider"])["invitations"]
            self.call(
                "POST",
                party,
                self.tokens["outsider"],
                {"character_id": roles["outsider"]["id"], "action": "accept", "target": invitation["id"]},
            )
            for account in ("leader", "outsider"):
                self.assertEqual(self.call("POST", group, self.tokens[account], enable), ready)
            self.call("POST", group, self.tokens["leader"], sample, status=201)
            self.assertEqual(self.call("GET", group, self.tokens["outsider"]), received)
            self.assertEqual(self.call("GET", path, self.tokens["outsider"]), empty)
            self.assertEqual(self.call("GET", path, self.tokens["member"]), ready)

    def test_guild_room_requires_fresh_listening_after_restart(self):
        """Keep memberships across a restart without replaying sound from before consent."""
        path = "/world/guild/signal"
        listen = {"receive_only": True}
        silent = {"enabled": False, "samples": []}
        ready = {"enabled": True, "samples": []}
        tone = {"samples": [128, 138, 148, 138, 128, 118, 108, 118] * 8}
        with patch("pwm.api.local_world.monotonic", return_value=2_000), self.serve():
            leader = self.enter("leader")
            member = self.enter("member")
            guild = self.act("leader", "create", name="Aster Workshop")["guild"]
            self.act("leader", "invite", target=member["id"])
            self.act("member", "accept", guild_id=guild["id"])
            self.call("POST", path, self.tokens["leader"], {"enabled": True})
            self.call("POST", path, self.tokens["member"], listen)
            self.call("POST", path, self.tokens["leader"], tone, status=201)

        with patch("pwm.api.local_world.monotonic", return_value=2_000), self.serve():
            for account, role in (("leader", leader), ("member", member)):
                self.enter(account, role)
                self.assertEqual(self.guild(account)["guild"]["id"], guild["id"])
                self.assertEqual(self.call("GET", path, self.tokens[account]), silent)
            sender, listener = self.tokens["leader"], self.tokens["member"]
            self.call("POST", path, sender, tone, status=409)
            self.call("POST", path, sender, {"enabled": True})
            self.call("POST", path, sender, tone, status=201)
            self.assertEqual(self.call("POST", path, listener, listen), ready)
            self.call("POST", path, sender, tone, status=201)
            self.assertEqual(
                self.call("GET", path, listener), ready | {"samples": [tone | {"sender_id": leader["id"]}]}
            )

    def test_guild_chat_checks_current_membership_and_separates_guild_histories(self):
        """Share the chat with accepted members until they leave the guild."""
        path = "/world/guild/chat"
        denied = {"error": "guild_membership_required"}
        with self.serve():
            self.assertEqual(self.call("GET", path, status=401), {"error": "session_required"})
            self.assertEqual(self.call("GET", path, self.tokens["member"], status=409), {"error": "enter_world_first"})
            roles = {account: self.enter(account) for account in ("leader", "member", "outsider")}
            leader_token, member_token, other_token = (self.tokens[name] for name in roles)
            first = self.act("leader", "create", name="Workshop")["guild"]
            second = self.act("outsider", "create", name="Library")["guild"]
            self.act("leader", "invite", target=roles["member"]["id"])

            first_message = {"author": roles["leader"], "text": "Meet at the workshop"}
            self.assertEqual(
                self.call("POST", path, leader_token, {"text": " Meet at the workshop "}, status=201),
                {"message": first_message},
            )
            self.assertEqual(self.call("GET", path, member_token, status=403), denied)
            self.assertEqual(self.call("POST", path, member_token, {"text": "Waiting"}, status=403), denied)
            self.assertEqual(self.call("GET", path, other_token), {"messages": []})
            second_message = {"author": roles["outsider"], "text": "Meet at the library"}
            self.assertEqual(
                self.call("POST", path, other_token, {"text": second_message["text"]}, status=201),
                {"message": second_message},
            )

            self.act("member", "accept", guild_id=first["id"])
            self.assertEqual(self.call("GET", path, member_token), {"messages": [first_message]})
            for value in (None, " ", "one\ntwo", "x" * 257):
                with self.subTest(value=value):
                    self.assertEqual(
                        self.call("POST", path, member_token, {"text": value}, status=400),
                        {"error": "invalid_chat_text"},
                    )
            reply = {"author": roles["member"], "text": "On my way"}
            self.assertEqual(
                self.call("POST", path, member_token, {"text": reply["text"]}, status=201), {"message": reply}
            )
            self.assertEqual(self.call("GET", path, leader_token), {"messages": [first_message, reply]})

            self.act("member", "leave")
            self.assertEqual(self.call("GET", path, member_token, status=403), denied)
            self.assertEqual(self.call("POST", path, member_token, {"text": "I left"}, status=403), denied)
            self.act("outsider", "invite", target=roles["member"]["id"])
            self.act("member", "accept", guild_id=second["id"])
            self.assertEqual(self.call("GET", path, member_token), {"messages": [second_message]})
            self.assertEqual(self.call("GET", path, leader_token), {"messages": [first_message, reply]})

        with self.serve():
            for account in roles:
                self.enter(account, roles[account])
                self.assertEqual(self.call("GET", path, self.tokens[account]), {"messages": []})

    def test_guild_chat_delivers_bounded_pcm_clips_only_to_members_without_persistence(self):
        """Deliver a separate PCM message to guild members, without saving it across restart."""
        path = "/world/guild/chat"
        clip = {"pcm_u8": b64encode(bytes([112, 144]) * 4_000).decode("ascii")}
        message = {"audio": clip | {"sample_rate_hz": 8_000}}

        with self.serve():
            roles = {account: self.enter(account) for account in ("leader", "member", "outsider", "candidate")}
            first = self.act("leader", "create", name="Workshop")["guild"]
            self.act("outsider", "create", name="Library")
            self.act("leader", "invite", target=roles["member"]["id"])
            self.act("member", "accept", guild_id=first["id"])

            self.call("POST", path, self.tokens["candidate"], clip, status=403)
            sent = [self.call("POST", path, self.tokens["leader"], clip, status=201)["message"] for _ in range(2)]
            self.assertNotEqual(sent[0].get("id"), sent[1].get("id"))
            for recorded in sent:
                self.assertRegex(recorded["id"], r"^[0-9a-f]{32}$")
                self.assertEqual(recorded, message | {"author": roles["leader"], "id": recorded["id"]})
            self.assertEqual(self.call("GET", path, self.tokens["member"]), {"messages": sent})
            self.assertEqual(self.call("GET", path, self.tokens["outsider"]), {"messages": []})

            self.call("POST", path, self.tokens["member"], clip | {"text": "mixed"}, status=400)
            self.call("POST", path, self.tokens["member"], {"pcm_u8": "?"}, status=400)
            oversized = {"pcm_u8": b64encode(bytes([128]) * 8_001).decode("ascii")}
            self.call("POST", path, self.tokens["member"], oversized, status=400)
            self.assertEqual(self.call("GET", path, self.tokens["member"]), {"messages": sent})

            self.act("member", "leave")
            self.call("GET", path, self.tokens["member"], status=403)
            self.call("POST", path, self.tokens["member"], clip, status=403)

        with self.serve():
            self.enter("leader", roles["leader"])
            self.assertEqual(self.call("GET", path, self.tokens["leader"]), {"messages": []})

    def test_invite_right_can_be_granted_revoked_and_lost_on_leaving(self):
        """Authorize invitations and roster access through current guild membership."""
        with self.serve():
            self.assertEqual(self.call("GET", ROUTE, status=401), {"error": "session_required"})
            self.assertEqual(self.call("GET", ROUTE, self.tokens["leader"], status=409), {"error": "enter_world_first"})
            roles = {account: self.enter(account) for account in ACCOUNTS}
            guild = self.act("leader", "create", name="Workshop")["guild"]
            invitation = {"id": guild["id"], "name": "Workshop"}
            leader = {**roles["leader"], "can_invite": True, "can_withdraw": True}
            ordinary_member = {**roles["member"], "can_invite": False, "can_withdraw": False}
            recruiter = ordinary_member | {"can_invite": True}
            self.assertEqual(guild["leader_id"], leader["id"])
            self.assertEqual(guild["members"], [leader])
            self.act("leader", "invite", target=roles["member"]["id"])
            self.assertEqual(self.guild("member"), {"guild": None, "invitations": [invitation]})
            self.assertEqual(
                self.act("outsider", "accept", guild_id=guild["id"], status=404),
                {"error": "guild_invitation_not_found"},
            )
            self.assertEqual(self.guild("outsider"), EMPTY)
            joined = self.act("member", "accept", guild_id=guild["id"])
            self.assertEqual(joined["guild"]["members"], [leader, ordinary_member])
            self.assertEqual(
                self.act("member", "invite", target=roles["candidate"]["id"], status=403),
                {"error": "guild_invite_permission_required"},
            )
            self.assertEqual(
                self.act("member", "set_invite_permission", target=ordinary_member["id"], allowed=True, status=403),
                {"error": "guild_leader_required"},
            )
            self.assertEqual(
                self.act("leader", "set_invite_permission", target=roles["outsider"]["id"], allowed=True, status=404),
                {"error": "guild_member_not_found"},
            )
            self.assertEqual(self.guild("leader")["guild"]["members"], [leader, ordinary_member])
            granted = self.act("leader", "set_invite_permission", target=ordinary_member["id"], allowed=True)
            self.assertEqual(granted["guild"]["members"], [leader, recruiter])

        with self.serve():
            for account, role in roles.items():
                self.enter(account, role)
            self.assertEqual(self.guild("member")["guild"]["members"], [leader, recruiter])
            self.assertEqual(self.act("leader", "leave", status=409), {"error": "guild_has_members"})
            self.assertEqual(self.guild("leader")["guild"]["members"], [leader, recruiter])
            self.act("member", "invite", target=roles["candidate"]["id"])
            self.assertEqual(self.guild("candidate"), {"guild": None, "invitations": [invitation]})
            self.act("leader", "set_invite_permission", target=ordinary_member["id"], allowed=False)
            self.assertEqual(self.guild("member")["guild"]["members"], [leader, ordinary_member])
            self.assertEqual(
                self.act("member", "invite", target=roles["outsider"]["id"], status=403),
                {"error": "guild_invite_permission_required"},
            )
            self.assertEqual(self.guild("outsider"), EMPTY)
            accepted = self.act("candidate", "accept", guild_id=guild["id"])
            candidate = {**roles["candidate"], "can_invite": False, "can_withdraw": False}
            self.assertEqual(accepted["guild"]["members"], [leader, ordinary_member, candidate])

            self.act("leader", "set_invite_permission", target=ordinary_member["id"], allowed=True)
            self.assertEqual(self.act("member", "leave"), EMPTY)
            self.assertEqual(self.guild("member"), EMPTY)
            self.assertEqual(
                self.act("member", "invite", target=roles["outsider"]["id"], status=409),
                {"error": "guild_membership_required"},
            )
            self.assertEqual(self.guild("leader")["guild"]["members"], [leader, candidate])

        with self.serve():
            self.enter("member", roles["member"])
            self.assertEqual(self.guild("member"), EMPTY)

    def test_a_lone_leader_can_leave_and_remove_pending_invitations(self):
        """Remove a guild and its pending invitations when its last member leaves."""
        with self.serve():
            self.enter("leader")
            candidate = self.enter("candidate")
            created = self.act("leader", "create", name="Workshop")["guild"]
            self.act("leader", "invite", target=candidate["id"])
            self.assertEqual(
                self.guild("candidate"),
                {
                    "guild": None,
                    "invitations": [{"id": created["id"], "name": "Workshop"}],
                },
            )
            self.assertEqual(self.act("leader", "leave"), EMPTY)
            self.assertEqual(self.guild("candidate"), EMPTY)
            self.assertEqual(
                self.act("candidate", "accept", guild_id=created["id"], status=404),
                {"error": "guild_invitation_not_found"},
            )
