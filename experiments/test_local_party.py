from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from local_world import LocalWorldServer
from test_local_accounts import OTHER_KEY, together
from test_local_world import TEST_KEY, request


ACCOUNTS = {
    "north": TEST_KEY,
    "west": OTHER_KEY,
    "south": "another-key-for-party-tests-only",
}


class PartyTest(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.database = directory / "party.sqlite3"
        self.roles = {}
        self.now = 2_000

    @contextmanager
    def serve(self):
        with LocalWorldServer(self.database, accounts=ACCOUNTS, port=0) as server:
            server.clock = lambda: self.now
            self.port = server.server_port
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                self.tokens = {}
                for name, key in ACCOUNTS.items():
                    status, session = request(self.port, "POST", "/session", key)
                    self.assertEqual(status, 201)
                    self.tokens[name] = session["token"]
                yield
            finally:
                server.shutdown()
                thread.join()

    def call(self, player, method, path, body=None, *, status=200):
        result, response = request(self.port, method, path, self.tokens.get(player), body)
        self.assertEqual(result, status, response)
        return response

    def enter(self, player):
        if player not in self.roles:
            role = self.call(player, "POST", "/characters", {"name": player}, status=201)
            self.roles[player] = role["id"]
        return self.call(
            player, "POST", "/world/enter", {"character_id": self.roles[player], "locale": "EN"},
        )

    def party(self, player):
        return self.call(player, "GET", "/world/party")

    def act(self, player, action, target=None, *, status=200):
        body = {"character_id": self.roles[player], "action": action}
        if target is not None:
            body["target"] = target
        return self.call(player, "POST", "/world/party", body, status=status)

    def test_invite_decline_join_transfer_and_expire_after_restart(self):
        with self.serve():
            self.call(None, "GET", "/world/party", status=401)
            self.call("north", "GET", "/world/party", status=409)
            for name in ACCOUNTS:
                self.enter(name)
            created = self.act("north", "invite", self.roles["west"])["party"]
            party_id = created["id"]
            self.assertEqual(created["leader_id"], self.roles["north"])
            invitation = self.party("west")["invitations"][0]
            self.assertEqual(invitation["party_id"], party_id)
            self.assertEqual(self.party("south"), {"party": None, "invitations": []})
            self.act("south", "accept", invitation["id"], status=409)

            self.assertEqual(self.act("west", "decline", invitation["id"])["invitations"], [])
            self.act("north", "invite", self.roles["west"])
            renewal = self.party("west")["invitations"][0]
            self.assertNotEqual(renewal["id"], invitation["id"])
            self.act("west", "accept", invitation["id"], status=409)
            joined = self.act("west", "accept", renewal["id"])["party"]
            self.assertEqual([member["id"] for member in joined["members"]], [self.roles["north"], self.roles["west"]])
            self.assertEqual(self.party("north")["party"], joined)
            self.assertEqual(self.act("west", "invite", self.roles["south"], status=409)["error"], "leader_required")

        with self.serve():
            for name in ACCOUNTS:
                self.enter(name)
            self.assertEqual(self.party("west")["party"], joined)
            self.assertIsNone(self.act("north", "leave", party_id)["party"])
            self.assertEqual(self.party("west")["party"]["leader_id"], self.roles["west"])
            self.act("west", "invite", self.roles["south"])
            invite = self.party("south")["invitations"][0]
            self.now = invite["expires_at"]
            self.assertEqual(self.party("south")["invitations"], [])
            self.act("south", "accept", invite["id"], status=409)
            self.assertIsNone(self.act("west", "leave", party_id)["party"])
            new_party = self.act("west", "invite", self.roles["south"])["party"]
            self.assertNotEqual(new_party["id"], party_id)
            self.act("west", "leave", party_id, status=409)
            self.act("south", "accept", invite["id"], status=409)
            self.assertIsNone(self.party("south")["party"])

    def test_concurrent_invitations_admit_a_character_to_only_one_group(self):
        with self.serve():
            for name in ACCOUNTS:
                self.enter(name)
            north, south = together(
                lambda: self.act("north", "invite", self.roles["west"])["party"],
                lambda: self.act("south", "invite", self.roles["west"])["party"],
            )
            invitations = {invite["party_id"]: invite["id"] for invite in self.party("west")["invitations"]}
            answers = together(*(
                lambda group=group: request(
                    self.port, "POST", "/world/party", self.tokens["west"], {
                        "character_id": self.roles["west"], "action": "accept", "target": invitations[group["id"]],
                    },
                )
                for group in (north, south)
            ))
            self.assertEqual(sorted(status for status, _ in answers), [200, 409])
            membership = self.party("west")
            self.assertEqual(membership["invitations"], [])
            accepted = next(response["party"] for status, response in answers if status == 200)
            self.assertEqual(membership["party"], accepted)
            loser = "north" if accepted["leader_id"] == self.roles["south"] else "south"
            self.assertEqual(len(self.party(loser)["party"]["members"]), 1)

    def test_invalid_or_unowned_party_commands_leave_state_unchanged(self):
        with self.serve():
            self.enter("north")
            self.enter("west")
            for body in ({"action": []}, {"action": "invite"}, {"action": "invite", "target": True}):
                with self.subTest(body=body):
                    self.call("north", "POST", "/world/party", {"character_id": self.roles["north"], **body}, status=400)
            self.act("north", "invite", self.roles["north"], status=409)
            self.act("north", "invite", 123456, status=404)
            self.call("north", "POST", "/world/party", {
                "character_id": self.roles["west"], "action": "invite", "target": self.roles["west"],
            }, status=409)
            self.assertEqual(self.party("north"), {"party": None, "invitations": []})
            self.assertEqual(self.party("west"), {"party": None, "invitations": []})
