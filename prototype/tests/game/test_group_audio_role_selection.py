"""Check audio opt-in identity when an account switches selected characters."""

import unittest
from unittest.mock import patch

import test_local_guild as guild_fixture
import test_local_party as party_fixture


def frame(sample):
    """Build one synthetic frame with a distinctive sample value."""
    return {"samples": [sample] * 64}


class GroupAudioRoleSelectionTest(unittest.TestCase):
    def room_fixture(self, case):
        """Start the HTTP world fixture for the selected room type."""
        fixture = case("runTest")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        return fixture

    def test_party_audio_subscription_is_cleared_across_role_switch_and_membership_change(self):
        party = self.room_fixture(party_fixture.PartyTest)
        with patch("pwm.api.local_world.monotonic", side_effect=lambda: party.now), party.serve():
            for account in ("north", "west", "south"):
                party.enter(account)
            primary_id = party.roles["north"]
            alternate = party.call("north", "POST", "/characters", {"name": "NorthAlternate"}, status=201)
            party.roles["north-alternate"] = alternate["id"]
            party.tokens["north-alternate"] = party.tokens["north"]
            party_id = party.join_party("north", "west")
            party.join_party("north", "south")
            party.act("north", "invite", party.roles["north-alternate"])
            party.enter("north-alternate")
            invitation = party.party("north-alternate")["invitations"][0]
            party.act("north-alternate", "accept", invitation["id"])

            path = "/world/party/signal"
            party.enter("north")
            party.call("north", "POST", path, {"enabled": True})
            party.call("west", "POST", path, {"enabled": True})
            party.call("south", "POST", path, {"enabled": True})
            party.call("north", "POST", path, frame(129), status=201)
            self.assertEqual(
                party.call("west", "POST", path, {"receive_only": True})["samples"],
                [
                    frame(129) | {"sender_id": primary_id},
                ],
            )

            party.call("north", "POST", path, {"receive_only": True})
            party.call("north", "POST", path, frame(130), status=409)
            party.call("south", "POST", path, frame(131), status=201)
            self.assertEqual(
                party.call("north", "GET", path)["samples"],
                [
                    frame(131) | {"sender_id": party.roles["south"]},
                ],
            )

            party.enter("north-alternate")
            self.assertEqual(party.call("north-alternate", "GET", path), {"enabled": False, "samples": []})
            party.call("north-alternate", "POST", path, {"receive_only": True})
            self.assertEqual(party.call("north-alternate", "GET", path)["samples"], [])
            party.call("south", "POST", path, frame(132), status=201)
            self.assertEqual(
                party.call("north-alternate", "GET", path)["samples"],
                [
                    frame(132) | {"sender_id": party.roles["south"]},
                ],
            )

            party.enter("north")
            self.assertEqual(party.call("north", "GET", path), {"enabled": False, "samples": []})
            party.call("north", "POST", path, {"receive_only": True})
            self.assertEqual(party.call("north", "GET", path)["samples"], [])

            party.leave("south", party_id)
            party.join_party("north", "south")
            self.assertEqual(
                party.call("south", "POST", path, frame(133), status=409), {"error": "group_signal_disabled"}
            )
            party.call("south", "POST", path, {"enabled": True})
            party.call("south", "POST", path, frame(134), status=201)
            self.assertEqual(
                party.call("north", "GET", path)["samples"],
                [
                    frame(134) | {"sender_id": party.roles["south"]},
                ],
            )

    def test_guild_audio_opt_in_is_role_bound_and_new_members_get_only_future_frames(self):
        guild = self.room_fixture(guild_fixture.LocalGuildTest)
        path = "/world/guild/signal"
        with patch("pwm.api.local_world.monotonic", return_value=33_000), guild.serve():
            leader = guild.enter("leader")
            primary = guild.enter("member")
            candidate = guild.enter("candidate")
            guild_id = guild.act("leader", "create", name="Role Audio Workshop")["guild"]["id"]
            guild.act("leader", "invite", target=primary["id"])
            guild.act("member", "accept", guild_id=guild_id)
            alternate = guild.call(
                "POST", "/characters", guild.tokens["member"], {"name": "MemberAlternate"}, status=201
            )
            guild.act("leader", "invite", target=alternate["id"])
            guild.enter("member", alternate)
            guild.act("member", "accept", guild_id=guild_id)

            guild.enter("member", primary)
            guild.call("POST", path, guild.tokens["member"], {"enabled": True})
            guild.call("POST", path, guild.tokens["leader"], {"enabled": True})
            guild.call("POST", path, guild.tokens["member"], frame(140), status=201)
            self.assertEqual(
                guild.call("GET", path, guild.tokens["leader"])["samples"],
                [
                    frame(140) | {"sender_id": primary["id"]},
                ],
            )
            guild.call("POST", path, guild.tokens["member"], {"receive_only": True})
            guild.call("POST", path, guild.tokens["member"], frame(141), status=409)
            guild.call("POST", path, guild.tokens["leader"], frame(142), status=201)
            self.assertEqual(
                guild.call("GET", path, guild.tokens["member"])["samples"],
                [
                    frame(142) | {"sender_id": leader["id"]},
                ],
            )

            guild.enter("member", alternate)
            self.assertEqual(guild.call("GET", path, guild.tokens["member"]), {"enabled": False, "samples": []})
            guild.call("POST", path, guild.tokens["member"], {"receive_only": True})
            self.assertEqual(guild.call("GET", path, guild.tokens["member"])["samples"], [])
            guild.call("POST", path, guild.tokens["leader"], frame(143), status=201)
            self.assertEqual(
                guild.call("GET", path, guild.tokens["member"])["samples"],
                [
                    frame(143) | {"sender_id": leader["id"]},
                ],
            )

            guild.act("leader", "invite", target=candidate["id"])
            guild.act("candidate", "accept", guild_id=guild_id)
            guild.call("POST", path, guild.tokens["candidate"], {"enabled": True})
            self.assertEqual(guild.call("GET", path, guild.tokens["candidate"])["samples"], [])
            guild.call("POST", path, guild.tokens["leader"], frame(144), status=201)
            self.assertEqual(
                guild.call("GET", path, guild.tokens["candidate"])["samples"],
                [
                    frame(144) | {"sender_id": leader["id"]},
                ],
            )

            guild.enter("member", primary)
            self.assertEqual(guild.call("GET", path, guild.tokens["member"]), {"enabled": False, "samples": []})
            guild.call("POST", path, guild.tokens["member"], {"receive_only": True})
            guild.call("POST", path, guild.tokens["leader"], frame(145), status=201)
            self.assertEqual(
                guild.call("GET", path, guild.tokens["member"])["samples"],
                [
                    frame(145) | {"sender_id": leader["id"]},
                ],
            )


if __name__ == "__main__":
    unittest.main()
