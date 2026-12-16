"""Check one-way voice blocks and buffered signal delivery in all group rooms."""

import unittest
from unittest.mock import patch

import test_local_guild as guild_fixture
import test_local_party as party_fixture

from pwm.api.local_world import GROUP_SIGNAL_LIMIT


def frame(sample):
    """Build one synthetic frame with a distinctive sample value."""
    return {"samples": [sample] * 64}


class GroupSignalBlockTest(unittest.TestCase):
    def room_fixture(self, case):
        """Create and clean up one existing campaign fixture."""
        fixture = case("runTest")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        return fixture

    def exchange(self, call, path, sender, listener, third, role_ids):
        """Check buffered frames, one-way blocking, and cursor-based reads."""
        ready = {"enabled": True, "samples": []}
        for account in (sender, listener, third):
            self.assertEqual(call(account, "POST", path, {"enabled": True}), ready)

        first, second, fresh, reverse = (frame(sample) for sample in (121, 122, 123, 124))
        call(sender, "POST", path, first, status=201)
        call(listener, "POST", "/world/friends", {"action": "block", "target": role_ids["sender"]})
        listener_before = call(listener, "POST", path, {"after": ""})
        self.assertEqual(listener_before, ready | {"cursor": ""})

        third_first = call(third, "POST", path, {"after": ""})
        self.assertEqual(third_first["samples"], [first | {"sender_id": role_ids["sender"]}])
        third_cursor = third_first["cursor"]

        call(sender, "POST", path, second, status=201)
        third_second = call(third, "POST", path, {"after": third_cursor})
        self.assertEqual(third_second["samples"], [second | {"sender_id": role_ids["sender"]}])
        third_cursor = third_second["cursor"]

        call(listener, "POST", path, reverse, status=201)
        self.assertEqual(
            call(sender, "POST", path, {"after": ""})["samples"],
            [
                reverse | {"sender_id": role_ids["listener"]},
            ],
        )
        third_reverse = call(third, "POST", path, {"after": third_cursor})
        self.assertEqual(third_reverse["samples"], [reverse | {"sender_id": role_ids["listener"]}])
        third_cursor = third_reverse["cursor"]

        call(listener, "POST", "/world/friends", {"action": "unblock", "target": role_ids["sender"]})
        self.assertEqual(call(listener, "POST", path, {"after": ""}), ready | {"cursor": ""})
        call(sender, "POST", path, fresh, status=201)
        received = call(listener, "POST", path, {"after": ""})
        self.assertEqual(received["samples"], [fresh | {"sender_id": role_ids["sender"]}])
        listener_cursor = received["cursor"]
        self.assertEqual(
            call(listener, "POST", path, {"after": listener_cursor}),
            {
                "enabled": True,
                "samples": [],
                "cursor": listener_cursor,
            },
        )

        third_fresh = call(third, "POST", path, {"after": third_cursor})
        self.assertEqual(third_fresh["samples"], [fresh | {"sender_id": role_ids["sender"]}])

        call(third, "POST", path, frame(120), status=201)
        call(sender, "POST", path, fresh, status=201)
        playback = call(listener, "POST", path, {"after": listener_cursor})
        self.assertEqual(
            playback["samples"],
            [
                frame(120) | {"sender_id": role_ids["third"]},
                fresh | {"sender_id": role_ids["sender"]},
            ],
        )
        listener_cursor = playback["cursor"]
        third_cursor = call(third, "POST", path, {"after": third_fresh["cursor"]})["cursor"]

        unread_before_toggle = frame(125)
        call(sender, "POST", path, unread_before_toggle, status=201)
        call(listener, "POST", "/world/friends", {"action": "block", "target": role_ids["sender"]})
        call(listener, "POST", "/world/friends", {"action": "unblock", "target": role_ids["sender"]})
        listener_history = call(listener, "POST", path, {"after": ""})
        self.assertNotIn(unread_before_toggle | {"sender_id": role_ids["sender"]}, listener_history["samples"])
        third_history = call(third, "POST", path, {"after": third_cursor})
        self.assertEqual(
            third_history["samples"],
            [
                unread_before_toggle | {"sender_id": role_ids["sender"]},
            ],
        )

        call(listener, "POST", "/world/friends", {"action": "block", "target": role_ids["sender"]})
        audible = frame(126)
        call(third, "POST", path, audible, status=201)
        for _ in range(GROUP_SIGNAL_LIMIT):
            call(sender, "POST", path, second, status=201)

        resumed = call(listener, "POST", path, {"after": listener_cursor})
        self.assertEqual(resumed["samples"], [audible | {"sender_id": role_ids["third"]}])
        self.assertEqual(call(listener, "POST", path, {"after": resumed["cursor"]})["samples"], [])
        self.assertEqual(
            call(third, "POST", path, {"after": ""})["samples"],
            [second | {"sender_id": role_ids["sender"]}] * GROUP_SIGNAL_LIMIT,
        )

    def test_party_and_instance_filter_independently_for_each_listener(self):
        for path in ("/world/party/signal", "/world/party/instance/signal"):
            party = self.room_fixture(party_fixture.PartyTest)
            with (
                self.subTest(path=path),
                patch("pwm.api.local_world.monotonic", side_effect=lambda: party.now),
                party.serve(),
            ):
                party.reach_annex("north", "west", "south")
                party.join_party("north", "west")
                party.join_party("north", "south")
                if path == "/world/party/instance/signal":
                    for account in ("north", "west", "south"):
                        party.command(account, "party_travel", "annex-gate")
                self.exchange(
                    party.call,
                    path,
                    "north",
                    "west",
                    "south",
                    {
                        "sender": party.roles["north"],
                        "listener": party.roles["west"],
                        "third": party.roles["south"],
                    },
                )

    def test_guild_signal_blocks_only_the_listener_that_blocked_the_sender(self):
        guild = self.room_fixture(guild_fixture.LocalGuildTest)
        path = "/world/guild/signal"
        with patch("pwm.api.local_world.monotonic", return_value=33_000), guild.serve():
            roles = {account: guild.enter(account) for account in ("leader", "member", "candidate")}
            guild_id = guild.act("leader", "create", name="Signal Block Workshop")["guild"]["id"]
            for account in ("member", "candidate"):
                guild.act("leader", "invite", target=roles[account]["id"])
                guild.act(account, "accept", guild_id=guild_id)
            self.exchange(
                lambda account, method, route, body, status=200: guild.call(
                    method,
                    route,
                    guild.tokens[account],
                    body,
                    status=status,
                ),
                path,
                "leader",
                "member",
                "candidate",
                {
                    "sender": roles["leader"]["id"],
                    "listener": roles["member"]["id"],
                    "third": roles["candidate"]["id"],
                },
            )


if __name__ == "__main__":
    unittest.main()
