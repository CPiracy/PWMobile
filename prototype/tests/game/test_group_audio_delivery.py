"""Replay the synthetic audio delivery checks across local group rooms."""

import unittest
from unittest.mock import patch

import test_local_guild as guild_tests
import test_local_party as party_tests

FRAME_COUNT = 125
SAMPLES_PER_FRAME = 64
POLL_INTERVAL = 20


class GroupAudioDeliveryTest(unittest.TestCase):
    def party_fixture(self):
        fixture = party_tests.PartyTest("runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        return fixture

    def guild_fixture(self):
        fixture = guild_tests.LocalGuildTest("runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        return fixture

    def assert_room_signal(self, fixture, route, senders, receiver, outsider, role_ids, *, guild=False):
        def call(account, method, body=None, *, status=200):
            if guild:
                return fixture.call(method, route, fixture.tokens[account], body, status=status)
            return fixture.call(account, method, route, body, status=status)

        call(receiver, "POST", {"receive_only": True})
        for speaker in senders:
            call(speaker, "POST", {"enabled": True})

        denied_status = 409 if route == "/world/party/instance/signal" else 403
        call(outsider, "GET", status=denied_status)

        cursor = ""
        expected = []
        for batch_start in range(0, FRAME_COUNT, POLL_INTERVAL):
            batch_end = min(batch_start + POLL_INTERVAL, FRAME_COUNT)
            for index in range(batch_start, batch_end):
                speaker = senders[index % len(senders)]
                samples = [(index + offset) % 256 for offset in range(SAMPLES_PER_FRAME)]
                call(speaker, "POST", {"samples": samples}, status=201)
                expected.append({"sender_id": role_ids[speaker], "samples": samples})

            received = call(receiver, "POST", {"after": cursor})
            self.assertEqual(received["samples"], expected[batch_start:batch_end])
            cursor = received["cursor"]
            repeated = call(receiver, "POST", {"after": cursor})
            self.assertEqual(repeated, received | {"samples": []})

        self.assertEqual(len(expected), FRAME_COUNT)
        self.assertEqual(call(receiver, "POST", {"after": cursor})["samples"], [])

    def test_group_audio_delivery_across_party_guild_and_instance_rooms(self):
        """Keep PCM bytes and source identity intact in each receive-only room."""
        party = self.party_fixture()
        party_accounts = party_tests.ACCOUNTS | {"east": "fourth-group-audio-delivery-test-account-key"}
        party.now = 2_000

        with (
            patch("pwm.api.local_world.monotonic", side_effect=lambda: party.now),
            party.serve(accounts=party_accounts),
        ):
            for account in party_accounts:
                party.enter(account)
            party.join_party("north", "west")
            party.join_party("north", "south")
            party_roles = party.roles
            self.assert_room_signal(party, "/world/party/signal", ("north", "west"), "south", "east", party_roles)

            for account in party_accounts:
                party.reach_annex(account)
            party.join_party("north", "east")
            instance = party.command("north", "party_travel", "annex-gate")["instance"]
            for account in ("west", "south"):
                entered = party.command(account, "party_travel", "annex-gate")["instance"]
                self.assertEqual(entered["id"], instance["id"])
            neighbor = party.command("east", "travel", "annex-gate")["instance"]
            self.assertNotEqual(neighbor["id"], instance["id"])
            self.assert_room_signal(
                party, "/world/party/instance/signal", ("north", "west"), "south", "east", party_roles
            )

        guild = self.guild_fixture()
        with patch("pwm.api.local_world.monotonic", return_value=33_000), guild.serve():
            roles = {account: guild.enter(account) for account in guild_tests.ACCOUNTS}
            first = guild.act("leader", "create", name="Workshop")["guild"]
            for account in ("member", "candidate"):
                guild.act("leader", "invite", target=roles[account]["id"])
                guild.act(account, "accept", guild_id=first["id"])
            self.assert_room_signal(
                guild,
                "/world/guild/signal",
                ("leader", "member"),
                "candidate",
                "outsider",
                {name: role["id"] for name, role in roles.items()},
                guild=True,
            )
