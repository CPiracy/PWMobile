"""Check one-way text and audio blocks in local Party and Guild chat."""

import unittest
from base64 import b64encode

import test_local_friends as friends_tests
import test_local_guild as guild_tests
import test_local_party as party_tests

CLIP = {"pcm_u8": b64encode(bytes([112, 144]) * 4_000).decode("ascii")}


class GroupChatBlockTest(unittest.TestCase):
    def room_fixture(self, case):
        """Create a group fixture with its own test database."""
        fixture = case("runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        return fixture

    def assert_one_way_block(self, fixture, route, author, blocker, third, role_ids, *, guild=False):
        """Filter one blocked author's current and future text and audio for one reader."""

        def call(account, method, body=None, *, status=200):
            if guild:
                return fixture.call(method, route, fixture.tokens[account], body, status=status)
            return fixture.call(account, method, route, body, status=status)

        def block(action):
            return friends_tests.LocalFriendsTest.call(
                fixture,
                "POST",
                "/world/friends",
                fixture.tokens[blocker],
                {"action": action, "target": role_ids[author]},
            )

        initial = [
            call(author, "POST", {"text": "Before blocking"}, status=201)["message"],
            call(author, "POST", CLIP, status=201)["message"],
        ]
        self.assertEqual(call(blocker, "GET"), {"messages": initial})
        self.assertEqual(call(third, "GET"), {"messages": initial})

        block("block")
        self.assertEqual(call(blocker, "GET"), {"messages": []})
        later = [
            call(author, "POST", {"text": "After blocking"}, status=201)["message"],
            call(author, "POST", CLIP, status=201)["message"],
        ]
        self.assertEqual(call(blocker, "GET"), {"messages": []})
        self.assertEqual(call(third, "GET"), {"messages": initial + later})

        replies = [
            call(blocker, "POST", {"text": "Reply"}, status=201)["message"],
            call(blocker, "POST", CLIP, status=201)["message"],
        ]
        self.assertEqual(call(blocker, "GET"), {"messages": replies})
        self.assertEqual(call(author, "GET"), {"messages": initial + later + replies})
        self.assertEqual(call(third, "GET"), {"messages": initial + later + replies})

        block("unblock")
        self.assertEqual(call(blocker, "GET"), {"messages": initial + later + replies})

    def test_party_text_and_audio_follow_the_readers_one_way_block(self):
        """Hide a Party author's history only from the member who blocked them."""
        fixture = self.room_fixture(party_tests.PartyTest)
        with fixture.serve():
            for account in ("north", "west", "south"):
                fixture.enter(account)
            fixture.join_party("north", "west")
            fixture.join_party("north", "south")
            self.assert_one_way_block(fixture, "/world/party/chat", "north", "west", "south", fixture.roles)

    def test_guild_text_and_audio_follow_the_readers_one_way_block(self):
        """Hide a Guild author's history only from the member who blocked them."""
        fixture = self.room_fixture(guild_tests.LocalGuildTest)
        with fixture.serve():
            roles = {account: fixture.enter(account) for account in ("leader", "member", "candidate")}
            guild_id = fixture.act("leader", "create", name="Workshop")["guild"]["id"]
            for account in ("member", "candidate"):
                fixture.act("leader", "invite", target=roles[account]["id"])
                fixture.act(account, "accept", guild_id=guild_id)
            self.assert_one_way_block(
                fixture,
                "/world/guild/chat",
                "leader",
                "member",
                "candidate",
                {account: role["id"] for account, role in roles.items()},
                guild=True,
            )


if __name__ == "__main__":
    unittest.main()
