from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from local_world import LocalWorldServer
from test_local_accounts import OTHER_KEY
from test_local_world import TEST_KEY, request


ACCOUNTS = {
    "leader": TEST_KEY,
    "member": OTHER_KEY,
    "candidate": "candidate-key-for-guild-tests-only",
    "outsider": "outsider-key-for-guild-tests-only",
}
ROUTE = "/world/guild"
EMPTY = {"guild": None, "invitations": []}


class LocalGuildTest(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.database = directory / "guild.sqlite3"

    @contextmanager
    def serve(self):
        with LocalWorldServer(self.database, port=0, accounts=ACCOUNTS) as server:
            self.port = server.server_port
            worker = Thread(target=server.serve_forever)
            worker.start()
            try:
                self.tokens = {name: self.call("POST", "/session", key, status=201)["token"]
                               for name, key in ACCOUNTS.items()}
                yield
            finally:
                server.shutdown()
                worker.join()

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

    def test_invite_right_can_be_granted_revoked_and_lost_on_leaving(self):
        """Authorize invitations and roster access through current guild membership."""
        with self.serve():
            self.assertEqual(self.call("GET", ROUTE, status=401), {"error": "session_required"})
            self.assertEqual(self.call("GET", ROUTE, self.tokens["leader"], status=409),
                             {"error": "enter_world_first"})
            roles = {account: self.enter(account) for account in ACCOUNTS}
            guild = self.act("leader", "create", name="Workshop")["guild"]
            invitation = {"id": guild["id"], "name": "Workshop"}
            leader = {**roles["leader"], "can_invite": True}
            ordinary_member = {**roles["member"], "can_invite": False}
            recruiter = {**roles["member"], "can_invite": True}
            self.assertEqual(guild["leader_id"], leader["id"])
            self.assertEqual(guild["members"], [leader])
            self.act("leader", "invite", target=roles["member"]["id"])
            self.assertEqual(self.guild("member"), {"guild": None, "invitations": [invitation]})
            self.assertEqual(self.act("outsider", "accept", guild_id=guild["id"], status=404),
                             {"error": "guild_invitation_not_found"})
            self.assertEqual(self.guild("outsider"), EMPTY)
            joined = self.act("member", "accept", guild_id=guild["id"])
            self.assertEqual(joined["guild"]["members"], [leader, ordinary_member])
            self.assertEqual(self.act("member", "invite", target=roles["candidate"]["id"], status=403),
                             {"error": "guild_invite_permission_required"})
            self.assertEqual(self.act("member", "set_invite_permission", target=ordinary_member["id"],
                                      allowed=True, status=403), {"error": "guild_leader_required"})
            self.assertEqual(self.act("leader", "set_invite_permission", target=roles["outsider"]["id"],
                                      allowed=True, status=404), {"error": "guild_member_not_found"})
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
            self.assertEqual(self.act("member", "invite", target=roles["outsider"]["id"], status=403),
                             {"error": "guild_invite_permission_required"})
            self.assertEqual(self.guild("outsider"), EMPTY)
            accepted = self.act("candidate", "accept", guild_id=guild["id"])
            candidate = {**roles["candidate"], "can_invite": False}
            self.assertEqual(accepted["guild"]["members"], [leader, ordinary_member, candidate])

            self.act("leader", "set_invite_permission", target=ordinary_member["id"], allowed=True)
            self.assertEqual(self.act("member", "leave"), EMPTY)
            self.assertEqual(self.guild("member"), EMPTY)
            self.assertEqual(self.act("member", "invite", target=roles["outsider"]["id"], status=409),
                             {"error": "guild_membership_required"})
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
            self.assertEqual(self.guild("candidate"), {
                "guild": None, "invitations": [{"id": created["id"], "name": "Workshop"}],
            })
            self.assertEqual(self.act("leader", "leave"), EMPTY)
            self.assertEqual(self.guild("candidate"), EMPTY)
            self.assertEqual(self.act("candidate", "accept", guild_id=created["id"], status=404),
                             {"error": "guild_invitation_not_found"})
