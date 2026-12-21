import sqlite3
import unittest
from base64 import b64encode
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from listeners import running_listeners
from test_local_accounts import OTHER_KEY, together
from test_local_world import TEST_KEY, request

from pwm.api.local_world import LocalWorldServer
from pwm.game.local_campaign import CONTENT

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
        self.sequence = 0

    @contextmanager
    def serve(self, *, accounts=ACCOUNTS, **options):
        """Run the party fixture with a controlled clock.

        Args:
            accounts: Test accounts to sign in.
            **options: World configuration overrides.

        Yields:
            Control after the clients have signed in.
        """
        with LocalWorldServer(self.database, accounts=accounts, port=0, **options) as server:
            server.clock = lambda: self.now
            self.port = server.server_port
            with running_listeners(server):
                self.tokens = {}
                for name, key in accounts.items():
                    status, session = request(self.port, "POST", "/session", key)
                    self.assertEqual(status, 201)
                    self.tokens[name] = session["token"]
                yield

    def call(self, player, method, path, body=None, *, status=200):
        result, response = request(self.port, method, path, self.tokens.get(player), body)
        self.assertEqual(result, status, response)
        return response

    def enter(self, player):
        if player not in self.roles:
            role = self.call(player, "POST", "/characters", {"name": player}, status=201)
            self.roles[player] = role["id"]
        return self.call(
            player,
            "POST",
            "/world/enter",
            {"character_id": self.roles[player], "locale": "EN"},
        )

    def party(self, player):
        return self.call(player, "GET", "/world/party")

    def act(self, player, action, target=None, *, status=200, **extra):
        body = {"character_id": self.roles[player], "action": action, **extra}
        if target is not None:
            body["target"] = target
        return self.call(player, "POST", "/world/party", body, status=status)

    def leave(self, player, party_id, *, status=200):
        membership = self.party(player)["membership_id"]
        return self.act(player, "leave", party_id, membership_id=membership, status=status)

    def world(self, player):
        return self.call(player, "GET", "/world/state")["campaign"]

    def command(self, player, action, target, *, status=200, **extra):
        self.sequence += 1
        body = {
            "character_id": self.roles[player],
            "action": action,
            "target": target,
            "request_id": f"step-{self.sequence}",
            **extra,
        }
        response = self.call(player, "POST", "/world/action", body, status=status)
        return response["campaign"] if status == 200 else response

    def reach_annex(self, *players, quest=None):
        """Walk each role to the annex entrance.

        Args:
            players: Test account names.
            quest: Optional quest to accept at the guide before leaving.
        """
        for player in players:
            self.enter(player)
            self.command(player, "talk", "lab-guide")
            if quest is not None:
                self.command(player, "accept", quest)
            for z in range(1, 5):
                self.command(player, "move", [0, 0, z])

    def begin_annex_survey(self):
        """Start the survey and add a second role after the leader's first step.

        Returns:
            The shared party ID and instance ID.
        """
        self.reach_annex("north", "west", quest="annex-survey")
        party_id = self.act("north", "invite", self.roles["west"])["party"]["id"]
        opened = self.command("north", "party_travel", "annex-gate")["instance"]
        self.command("north", "talk", "annex-surveyor")
        invitation = self.party("west")["invitations"][0]
        self.act("west", "accept", invitation["id"])
        joined = self.command("west", "party_travel", "annex-gate")["instance"]
        self.assertEqual(joined["id"], opened["id"])
        return party_id, opened["id"]

    def join_party(self, leader, invitee):
        party_id = self.act(leader, "invite", self.roles[invitee])["party"]["id"]
        invitation = self.party(invitee)["invitations"][0]
        self.assertEqual(invitation["party_id"], party_id)
        self.act(invitee, "accept", invitation["id"])
        return party_id

    def reach_vault(self, player, entry):
        self.enter(player)
        self.command(player, "talk", "lab-guide")
        self.command(player, "accept", "field-study")
        for x in range(1, 5):
            self.command(player, "move", [x, 0, 0])
        self.command(player, "travel", "field-path")
        self.command(player, "move", [1, 0, 0])
        self.command(player, "gather", "reed-bank")
        self.command(player, "move", [2, 0, 0])
        self.command(player, "use_skill", "field-mote", skill="spark")
        self.command(player, "move", [3, 0, 0])
        self.command(player, "use_skill", "field-mote", skill="strike")
        for x in range(2, -1, -1):
            self.command(player, "move", [x, 0, 0])
        self.command(player, "travel", "entry-path")
        for x in (3, 2):
            self.command(player, "move", [x, 0, 0])
        self.command(player, "turn_in", "field-study")
        self.command(player, "accept", "vault-trial")
        if entry == "study-gate":
            for x, z in ((1, 0), (0, 0), (0, 1), (0, 2)):
                self.command(player, "move", [x, 0, z])
        else:
            for x in (3, 4):
                self.command(player, "move", [x, 0, 0])
            self.command(player, "travel", "field-path")
            for x in range(1, 7):
                self.command(player, "move", [x, 0, 0])

    def test_party_audio_messages_have_stable_ids_and_only_reach_original_members(self):
        """Keep individual clips replayable without replaying them for a new membership."""
        path = "/world/party/chat"
        clip = {"pcm_u8": b64encode(bytes([112, 144]) * 4_000).decode("ascii")}
        with self.serve():
            for account in ACCOUNTS:
                self.enter(account)
            party_id = self.join_party("north", "west")
            first = self.call("north", "POST", path, clip, status=201)["message"]
            self.assertEqual(first["audio"], clip | {"sample_rate_hz": 8_000})
            self.assertEqual(first["author"]["id"], self.roles["north"])
            self.assertEqual(self.call("west", "GET", path), {"messages": [first]})
            self.assertEqual(self.call("west", "GET", path), {"messages": [first]})
            self.call("south", "GET", path, status=403)
            self.call("south", "POST", path, clip, status=403)
            self.join_party("north", "south")
            self.assertEqual(self.call("south", "GET", path), {"messages": []})
            second = self.call("north", "POST", path, clip, status=201)["message"]
            self.assertNotEqual(first["id"], second["id"])
            self.assertEqual(self.call("west", "GET", path), {"messages": [first, second]})
            self.assertEqual(self.call("south", "GET", path), {"messages": [second]})
            self.leave("west", party_id)
            self.call("west", "GET", path, status=403)
            self.join_party("north", "west")
            self.assertEqual(self.call("west", "GET", path), {"messages": []})
            self.assertEqual(self.call("south", "GET", path), {"messages": [second]})

        with self.serve():
            self.enter("north")
            self.assertEqual(self.call("north", "GET", path), {"messages": []})

    def test_group_signal_is_limited_to_enabled_current_party_sessions(self):
        """Keep muted and rejoining listeners outside the previously selected audience."""
        path = "/world/party/signal"
        empty = {"enabled": False, "samples": []}
        enabled = empty | {"enabled": True}
        samples = [128, 138, 148, 138, 128, 118, 108, 118] * 8
        frame = {"samples": samples}
        with patch("pwm.api.local_world.monotonic", side_effect=lambda: self.now), self.serve():
            for player in ACCOUNTS:
                self.enter(player)
            party_id = self.join_party("north", "west")
            self.call("south", "GET", path, status=403)
            self.assertEqual(self.call("west", "GET", path), empty)
            self.call("north", "POST", path, frame, status=409)
            for player in ("north", "west"):
                self.assertEqual(self.call(player, "POST", path, {"enabled": True}), enabled)
            for invalid in ([], samples + [128], samples[:-1] + [True], samples[:-1] + [256]):
                self.call("north", "POST", path, {"samples": invalid}, status=400)
            self.call("north", "POST", path, frame, status=201)
            self.call("south", "GET", path, status=403)
            self.join_party("north", "south")
            self.call("north", "POST", path, frame, status=201)
            message = frame | {"sender_id": self.roles["north"]}
            received = enabled | {"samples": [message]}
            self.assertEqual(self.call("west", "GET", path), enabled | {"samples": [message, message]})
            self.assertEqual(self.call("south", "GET", path), empty)
            self.assertEqual(self.call("south", "POST", path, {"enabled": True}), enabled)
            self.assertEqual(self.call("south", "GET", path), enabled)
            self.assertEqual(self.call("west", "POST", path, {"enabled": False}), empty)
            self.call("north", "POST", path, frame, status=201)
            self.assertEqual(self.call("west", "GET", path), empty)
            self.assertEqual(self.call("west", "POST", path, {"enabled": True}), enabled)
            self.assertEqual(self.call("west", "GET", path), enabled)
            self.call("north", "POST", path, frame, status=201)
            self.assertEqual(self.call("west", "GET", path), received)

            self.leave("west", party_id)
            self.call("west", "GET", path, status=403)
            self.join_party("north", "west")
            self.assertEqual(self.call("west", "GET", path), empty)
            self.call("west", "POST", path, {"enabled": True})
            self.assertEqual(self.call("west", "GET", path), enabled)
            self.call("north", "POST", path, frame, status=201)
            self.assertEqual(self.call("west", "GET", path), received)
            self.call("west", "DELETE", "/session")
            self.call("west", "GET", path, status=401)
            status, new_session = request(self.port, "POST", "/session", ACCOUNTS["west"])
            self.assertEqual(status, 201)
            self.tokens["west"] = new_session["token"]
            self.call("west", "GET", path, status=409)
            self.enter("west")
            self.assertEqual(self.call("west", "POST", path, {"enabled": True}), enabled)
            self.assertEqual(self.call("west", "GET", path), enabled)
            self.call("north", "POST", path, frame, status=201)
            self.assertEqual(self.call("west", "GET", path), received)
            self.leave("north", party_id)
            self.assertEqual(self.call("west", "GET", path), enabled)

        with patch("pwm.api.local_world.monotonic", side_effect=lambda: self.now), self.serve():
            self.enter("west")
            self.assertEqual(self.call("west", "GET", path), empty)

    def test_group_signal_receive_only_changes_sending_without_dropping_the_subscription(self):
        """Listen, switch to sending, mute the sender, and retain the common expiry."""
        path = "/world/party/signal"
        full = {"enabled": True}
        receive_only = {"receive_only": True}
        ready = full | {"samples": []}
        empty = {"enabled": False, "samples": []}
        sample = {"samples": [128, 138, 148, 138, 128, 118, 108, 118] * 8}
        reply = {"samples": [128, 148] * 32}
        with patch("pwm.api.local_world.monotonic", side_effect=lambda: self.now), self.serve():
            for player in ("north", "west"):
                self.enter(player)
            self.join_party("north", "west")
            self.assertEqual(self.call("north", "POST", path, full), ready)
            self.assertEqual(self.call("west", "POST", path, receive_only), ready)
            self.call("north", "POST", path, sample, status=201)
            received = full | {"samples": [sample | {"sender_id": self.roles["north"]}]}
            self.assertEqual(self.call("west", "GET", path), received)
            self.assertEqual(self.call("west", "POST", path, reply, status=409), {"error": "group_signal_receive_only"})
            self.assertEqual(self.call("north", "GET", path), ready)

            self.assertEqual(self.call("west", "POST", path, full), received)
            self.call("west", "POST", path, reply, status=201)
            sent = full | {"samples": [reply | {"sender_id": self.roles["west"]}]}
            self.assertEqual(self.call("north", "GET", path), sent)
            self.assertEqual(self.call("west", "POST", path, receive_only), received)
            self.assertEqual(self.call("west", "POST", path, reply, status=409), {"error": "group_signal_receive_only"})
            self.assertEqual(self.call("north", "GET", path), sent)

            self.now += 3
            self.assertEqual(self.call("west", "GET", path), ready)
            self.assertEqual(self.call("north", "GET", path), ready)
            self.assertEqual(self.call("west", "POST", path, {"enabled": False}), empty)
            self.call("north", "POST", path, sample, status=201)
            self.assertEqual(self.call("west", "GET", path), empty)
            self.assertEqual(self.call("west", "POST", path, receive_only), ready)

    def test_signal_poll_distinguishes_identical_frames_and_retries_for_each_listener(self):
        """Play consecutive equal frames once even if a listener retries a lost reply."""
        path = "/world/party/signal"
        frame = {"samples": [128, 138, 148, 138, 128, 118, 108, 118] * 8}
        start = {"after": ""}
        listen = {"receive_only": True}
        with patch("pwm.api.local_world.monotonic", side_effect=lambda: self.now), self.serve():
            for player in ("north", "west", "south"):
                self.enter(player)
            message = frame | {"sender_id": self.roles["north"]}
            for player in ("west", "south"):
                self.join_party("north", player)
                self.call(player, "POST", path, listen)
            self.call("north", "POST", path, {"enabled": True})
            for invalid in (None, False, 0, [], "bad"):
                self.call("west", "POST", path, {"after": invalid}, status=400)
            self.call("west", "POST", path, start | listen, status=400)
            self.call("north", "POST", path, frame, status=201)
            first = self.call("west", "POST", path, start)
            self.assertEqual(first["samples"], [message])
            self.assertEqual(self.call("west", "POST", path, start), first)
            after = {"after": first["cursor"]}
            self.assertEqual(self.call("west", "POST", path, after), first | {"samples": []})
            self.call("north", "POST", path, frame, status=201)
            second = self.call("west", "POST", path, after)
            self.assertEqual(second["samples"], [message])
            self.assertNotEqual(second["cursor"], first["cursor"])
            self.assertEqual(self.call("south", "POST", path, start)["samples"], [message, message])
            self.assertEqual(self.call("west", "GET", path), {"enabled": True, "samples": [message, message]})

            self.call("west", "POST", path, {"enabled": False})
            self.call("north", "POST", path, frame, status=201)
            self.call("west", "POST", path, listen)
            self.assertEqual(self.call("west", "POST", path, after)["samples"], [])
            self.now += 3
            self.call("north", "POST", path, frame, status=201)
            self.assertEqual(self.call("west", "POST", path, after)["samples"], [message])

    def test_instance_signal_requires_current_admission_and_fresh_entry(self):
        """Keep synthetic signals inside an active shared copy, including after reentry."""
        path, group = "/world/party/instance/signal", "/world/party/signal"
        accounts = ACCOUNTS | {"east": "another-key-for-instance-signal-only"}
        inactive = {"error": "active_party_instance_required"}
        empty = {"enabled": False, "samples": []}
        enabled = empty | {"enabled": True}
        sample = {"samples": [128, 138, 148, 138, 128, 118, 108, 118] * 8}
        with patch("pwm.api.local_world.monotonic", side_effect=lambda: self.now), self.serve(accounts=accounts):
            self.reach_annex(*accounts)
            for player in ("west", "south", "east"):
                party_id = self.join_party("north", player)
            self.assertEqual(self.call("east", "GET", path, status=409), inactive)

            instance = self.command("north", "party_travel", "annex-gate")["instance"]
            for player in ("west", "south"):
                self.assertEqual(self.command(player, "party_travel", "annex-gate")["instance"]["id"], instance["id"])
            neighbor = self.command("east", "travel", "annex-gate")["instance"]
            self.assertNotEqual(neighbor["id"], instance["id"])
            self.assertEqual(self.call("east", "POST", path, {"enabled": True}, status=409), inactive)
            for player in ("north", "south"):
                self.assertEqual(self.call(player, "POST", path, {"enabled": True}), enabled)
            self.assertEqual(self.call("west", "POST", path, {"receive_only": True}), enabled)
            self.call("north", "POST", path, sample, status=201)
            received = enabled | {"samples": [sample | {"sender_id": self.roles["north"]}]}
            for player in ("west", "south"):
                self.assertEqual(self.call(player, "GET", path), received)
            self.assertEqual(self.call("east", "GET", path, status=409), inactive)

            for player in ("north", "east"):
                self.assertEqual(self.call(player, "POST", group, {"enabled": True}), enabled)
            self.call("north", "POST", group, sample, status=201)
            self.assertEqual(self.call("east", "GET", group), received)
            self.assertEqual(self.call("west", "GET", group), empty)
            self.assertEqual(
                self.call("west", "POST", path, sample, status=409), {"error": "group_signal_receive_only"}
            )
            self.assertEqual(self.call("west", "POST", path, {"enabled": True}), received)
            self.call("west", "POST", path, sample, status=201)
            self.assertEqual(
                self.call("north", "GET", path), enabled | {"samples": [sample | {"sender_id": self.roles["west"]}]}
            )
            self.assertEqual(self.call("west", "GET", group), empty)

            self.command("west", "travel", "annex-exit")
            self.assertEqual(self.command("west", "party_travel", "annex-gate")["instance"]["id"], instance["id"])
            self.assertEqual(self.call("west", "GET", path), empty)
            self.assertEqual(self.call("west", "POST", path, {"enabled": True}), enabled)
            self.assertEqual(self.call("south", "GET", path), received)

            self.command("north", "travel", "annex-exit")
            self.assertEqual(self.command("north", "party_travel", "annex-gate")["instance"]["id"], instance["id"])
            self.assertEqual(self.call("south", "GET", path), enabled)
            self.assertEqual(self.call("north", "POST", path, {"enabled": True}), enabled)
            self.call("north", "POST", path, sample, status=201)
            self.assertEqual(self.call("south", "GET", path), received)
            self.leave("north", party_id)
            self.call("north", "GET", path, status=403)
            self.assertEqual(self.call("south", "GET", path), enabled)

            self.now = instance["deadline"] - 1
            self.call("west", "POST", path, sample, status=201)
            self.assertEqual(len(self.call("south", "GET", path)["samples"]), 1)
            self.now += 1
            self.assertEqual(self.call("south", "GET", path, status=409), inactive)
            for player in ("west", "south"):
                self.assertIsNone(self.world(player)["instance"])
                renewed = self.command(player, "party_travel", "annex-gate")["instance"]
                self.assertNotEqual(renewed["id"], instance["id"])
                self.assertEqual(self.call(player, "GET", path), empty)

    def test_restart_clears_unread_signals_and_subscriptions_in_both_rooms(self):
        """Restart with both rooms active before any unread sample could expire."""
        routes = ("/world/party/signal", "/world/party/instance/signal")
        empty = {"enabled": False, "samples": []}
        listeners = ("west", "south")
        with patch("pwm.api.local_world.monotonic", return_value=self.now), self.serve():
            self.reach_annex(*ACCOUNTS)
            for listener in listeners:
                self.join_party("north", listener)
            for player in ACCOUNTS:
                self.command(player, "party_travel", "annex-gate")
            for path in routes:
                self.call("north", "POST", path, {"enabled": True})
                for listener in listeners:
                    self.call(listener, "POST", path, {"receive_only": True})
                self.call("north", "POST", path, {"samples": [112, 144] * 32}, status=201)

        with patch("pwm.api.local_world.monotonic", return_value=self.now), self.serve():
            for player in ACCOUNTS:
                self.enter(player)
                for path in routes:
                    self.assertEqual(self.call(player, "GET", path), empty)
            for index, path in enumerate(routes):
                self.call("north", "POST", path, {"enabled": True})
                for listener in listeners:
                    subscribed = self.call(listener, "POST", path, {"receive_only": True})
                    self.assertEqual(subscribed, {"enabled": True, "samples": []})
                clip = {"samples": [96 + index, 160] * 32}
                self.call("north", "POST", path, clip, status=201)
                for listener in listeners:
                    self.assertEqual(
                        self.call(listener, "GET", path)["samples"], [clip | {"sender_id": self.roles["north"]}]
                    )

    def test_instance_signal_survives_leadership_transfer(self):
        """Keep both listeners in the same room while they exchange leadership."""
        path = "/world/party/instance/signal"
        before, after = {"samples": list(range(64))}, {"samples": list(range(255, 191, -1))}
        with patch("pwm.api.local_world.monotonic", side_effect=lambda: self.now), self.serve():
            self.reach_annex(*ACCOUNTS)
            party_id = self.join_party("north", "west")
            for player in ("north", "west"):
                self.command(player, "party_travel", "annex-gate")
                self.call(player, "POST", path, {"enabled": True})
            self.call("north", "POST", path, before, status=201)
            first = {"enabled": True, "samples": [before | {"sender_id": self.roles["north"]}]}
            self.assertEqual(self.call("west", "GET", path), first)

            transferred = self.act(
                "north", "transfer_leadership", self.roles["west"], membership_id=self.party("north")["membership_id"]
            )
            self.assertEqual(transferred["party"]["leader_id"], self.roles["west"])
            self.assertEqual(transferred["party"]["id"], party_id)
            self.call("west", "POST", path, after, status=201)
            second = {"enabled": True, "samples": [after | {"sender_id": self.roles["west"]}]}
            self.assertEqual(self.call("north", "GET", path), second)
            self.assertEqual(self.call("west", "GET", path), first)
            self.assertEqual(self.call("south", "GET", path, status=403), {"error": "party_membership_required"})

    def test_group_signal_keeps_independent_buffers_for_two_parties_in_one_zone(self):
        """Keep a listener's recent frame while another party fills its own buffer."""
        path = "/world/party/signal"
        accounts = ACCOUNTS | {"east": "fourth-local-test-account-party-east"}
        with patch("pwm.api.local_world.monotonic", side_effect=lambda: self.now), self.serve(accounts=accounts):
            for player in accounts:
                self.enter(player)
            for speaker, listener in (("north", "west"), ("south", "east")):
                self.join_party(speaker, listener)
                self.call(speaker, "POST", path, {"enabled": True})
                self.call(listener, "POST", path, {"receive_only": True})

            tone = {"samples": [120, 136] * 32}
            self.call("north", "POST", path, tone, status=201)
            self.assertEqual(self.call("east", "GET", path)["samples"], [])
            for index in range(33):
                self.call("south", "POST", path, {"samples": [index] * 64}, status=201)
            self.assertEqual(self.call("west", "GET", path)["samples"], [tone | {"sender_id": self.roles["north"]}])
            received = self.call("east", "GET", path)["samples"]
            self.assertEqual([frame["samples"][0] for frame in received], list(range(1, 33)))
            self.assertEqual({frame["sender_id"] for frame in received}, {self.roles["south"]})
            self.now += 3
            for listener in ("west", "east"):
                self.assertEqual(self.call(listener, "GET", path)["samples"], [])

    def test_listener_cursor_survives_a_speaker_leaving_the_shared_buffer(self):
        """Keep the other speaker's position across rollover, mute and a lost reply."""
        path = "/world/party/signal"
        with patch("pwm.api.local_world.monotonic", side_effect=lambda: self.now), self.serve():
            for player in ("north", "south", "west"):
                self.enter(player)
            for player in ("south", "west"):
                self.join_party("north", player)
            for speaker in ("north", "south"):
                self.call(speaker, "POST", path, {"enabled": True})
            self.call("west", "POST", path, {"receive_only": True})
            for index in range(32):
                speaker = "north" if index % 2 else "south"
                self.call(speaker, "POST", path, {"samples": [index] * 64}, status=201)
            first = self.call("west", "POST", path, {"after": ""})
            self.assertEqual([frame["samples"][0] for frame in first["samples"]], list(range(32)))
            after = {"after": first["cursor"]}
            self.call("north", "POST", path, {"enabled": False})
            frame = {"samples": [32] * 64}
            self.call("south", "POST", path, frame, status=201)
            resumed = self.call("west", "POST", path, after)
            self.assertEqual(resumed["samples"], [frame | {"sender_id": self.roles["south"]}])
            self.assertEqual(self.call("west", "POST", path, after), resumed)
            self.call("north", "POST", path, {"enabled": True})
            self.call("north", "POST", path, frame, status=201)
            latest = self.call("west", "POST", path, {"after": resumed["cursor"]})
            self.assertEqual(latest["samples"], [frame | {"sender_id": self.roles["north"]}])

    def test_group_signal_evicts_old_samples_and_expires_recent_samples(self):
        """Resume at the oldest retained frame after eviction and expire it on time."""
        path = "/world/party/signal"
        with patch("pwm.api.local_world.monotonic", side_effect=lambda: self.now), self.serve():
            for player in ("north", "west"):
                self.enter(player)
            self.join_party("north", "west")
            for player in ("north", "west"):
                self.call(player, "POST", path, {"enabled": True})
            self.call("north", "POST", path, {"samples": [128] * 64}, status=201)
            first = self.call("west", "POST", path, {"after": ""})
            for index in range(129, 162):
                self.call("north", "POST", path, {"samples": [index] * 64}, status=201)
            self.now += 2
            received = self.call("west", "GET", path)["samples"]
            self.assertEqual([frame["samples"][0] for frame in received], list(range(130, 162)))
            stale = {"after": first["cursor"]}
            resumed = self.call("west", "POST", path, stale)
            self.assertEqual(resumed["samples"], received)
            self.assertEqual(self.call("west", "POST", path, stale), resumed)
            current = {"after": resumed["cursor"]}
            self.assertEqual(self.call("west", "POST", path, current), resumed | {"samples": []})
            self.now += 1
            self.assertEqual(self.call("west", "GET", path), {"enabled": True, "samples": []})

    def test_follow_opt_in_moves_one_step_per_request_and_stops(self):
        with self.serve(party_follow=True):
            for player in ("north", "west", "south"):
                self.enter(player)
            self.join_party("north", "west")
            for x in range(1, 4):
                self.command("north", "move", [x, 0, 0])
            self.assertEqual(self.command("west", "follow_step", None, status=409), {"error": "follow_not_started"})
            self.assertEqual(
                self.command("west", "follow_start", self.roles["south"], status=409),
                {"error": "follow_target_unavailable"},
            )
            self.assertEqual(self.command("west", "follow_start", True, status=400), {"error": "invalid_target"})
            self.assertEqual(self.command("west", "follow_start", self.roles["north"])["position"], [0, 0, 0])

            body = {"character_id": self.roles["west"], "action": "follow_step", "request_id": "follow-once"}
            first = self.call("west", "POST", "/world/action", body)
            self.assertEqual(first["campaign"]["position"], [1, 0, 0])
            self.assertEqual(first["follow_target"], self.roles["north"])
            self.assertEqual(self.call("west", "POST", "/world/action", body), first)
            self.assertEqual(self.world("west")["position"], [1, 0, 0])
            self.assertEqual(self.world("north")["position"], [3, 0, 0])
            self.command("north", "move", [3, 0, 1])
            self.assertEqual(self.world("west")["position"], [1, 0, 0])
            for position in ([2, 0, 0], [3, 0, 0], [3, 0, 1], [3, 0, 1]):
                self.assertEqual(self.command("west", "follow_step", None)["position"], position)
            stopped = self.call(
                "west",
                "POST",
                "/world/action",
                {
                    "character_id": self.roles["west"],
                    "action": "follow_stop",
                    "request_id": "stop-following",
                },
            )
            self.assertIsNone(stopped["follow_target"])
            self.assertEqual(self.command("west", "follow_step", None, status=409), {"error": "follow_not_started"})
            self.assertEqual(self.world("west")["position"], [3, 0, 1])

    def test_follow_is_disabled_by_default_even_with_a_saved_target(self):
        with self.serve(party_follow=True):
            self.enter("north")
            self.enter("west")
            self.join_party("north", "west")
            self.command("north", "move", [1, 0, 0])
            self.command("west", "follow_start", self.roles["north"])
        with self.serve():
            self.enter("north")
            self.enter("west")
            for action, target in (("follow_start", self.roles["north"]), ("follow_step", None), ("follow_stop", None)):
                with self.subTest(action=action):
                    self.assertEqual(self.command("west", action, target, status=400), {"error": "unknown_action"})
            self.assertEqual(self.world("west")["position"], [0, 0, 0])

    def test_follow_rechecks_membership_and_online_presence(self):
        with self.serve(party_follow=True):
            self.enter("north")
            self.enter("west")
            party_id = self.join_party("north", "west")
            self.command("west", "move", [1, 0, 0])
            self.command("north", "follow_start", self.roles["west"])
            self.call("west", "DELETE", "/session")
            self.assertEqual(
                self.command("north", "follow_start", self.roles["west"], status=409),
                {"error": "follow_target_unavailable"},
            )
            self.assertEqual(
                self.command("north", "follow_step", None, status=409), {"error": "follow_target_unavailable"}
            )

            status, session = request(self.port, "POST", "/session", ACCOUNTS["west"])
            self.assertEqual(status, 201)
            self.tokens["west"] = session["token"]
            self.enter("west")
            self.leave("west", party_id)
            self.assertEqual(
                self.command("north", "follow_step", None, status=409), {"error": "follow_target_unavailable"}
            )
            self.join_party("north", "west")
            self.assertEqual(
                self.command("north", "follow_step", None, status=409), {"error": "follow_target_unavailable"}
            )
            self.assertEqual(self.world("north")["position"], [0, 0, 0])
            self.command("north", "follow_start", self.roles["west"])
            self.assertEqual(self.command("north", "follow_step", None)["position"], [1, 0, 0])

    def test_follow_uses_the_authored_wall_and_rejects_flight(self):
        with self.serve(party_follow=True):
            self.enter("north")
            self.enter("west")
            self.join_party("north", "west")
            for position in ([1, 0, 0], [2, 0, 0], [2, 0, 1]):
                self.command("north", "move", position)
            self.command("west", "move", [0, 0, 1])
            self.command("west", "follow_start", self.roles["north"])
            before = self.world("west")
            self.assertEqual(self.command("west", "follow_step", None, status=409), {"error": "blocked_position"})
            self.assertEqual(self.world("west"), before)
            self.command("north", "takeoff", None)
            self.assertEqual(
                self.command("west", "follow_step", None, status=409), {"error": "follow_location_unavailable"}
            )
            self.command("north", "land", None)
            self.command("west", "move", [0, 0, 0])
            self.assertEqual(self.command("west", "follow_step", None)["position"], [1, 0, 0])

    def test_follow_rejects_different_scenes_and_cannot_cross_private_instances(self):
        with self.serve(party_follow=True):
            self.reach_annex("north", "west")
            self.join_party("north", "west")
            self.command("west", "follow_start", self.roles["north"])
            shared = self.command("north", "party_travel", "annex-gate")["instance"]
            self.assertEqual(
                self.command("west", "follow_step", None, status=409), {"error": "follow_location_unavailable"}
            )
            self.assertEqual(self.world("west")["scene"], "lab-entry")
            solo = self.command("west", "travel", "annex-gate")["instance"]
            self.assertNotEqual(solo["id"], shared["id"])
            self.assertEqual(
                self.command("west", "follow_step", None, status=409), {"error": "follow_location_unavailable"}
            )
            self.assertEqual(
                self.command("west", "follow_start", self.roles["north"], status=409),
                {"error": "follow_location_unavailable"},
            )
            self.command("west", "follow_stop", None)
            self.assertEqual(self.world("west")["instance"]["id"], solo["id"])

    def test_explicit_default_target_survives_match_with_implicit_waiter(self):
        """Keep the caller's target and deadline through reconnect and group creation."""
        path = "/world/matchmaking"
        join = {"action": "join", "require_ready": True}
        annex = join | {"destination": "lab-annex"}
        with self.serve():
            self.enter("north")
            self.enter("west")
            waiting = self.call("north", "POST", path, join)
            self.assertEqual(waiting["status"], "waiting")
            self.now += 1
            selected = self.call("north", "POST", path, annex)
            self.assertEqual(selected, waiting | {"destination": "lab-annex"})
            self.assertEqual(self.call("north", "POST", path, join), selected)
            status, session = request(self.port, "POST", "/session", ACCOUNTS["north"])
            self.assertEqual(status, 201)
            self.tokens["north"] = session["token"]
            self.enter("north")
            self.assertEqual(self.call("north", "GET", path), selected)
            proposal = self.call("west", "POST", path, join)
            self.assertEqual((proposal["status"], proposal["destination"]), ("confirming", "lab-annex"))
            self.assertEqual(self.call("north", "GET", path), proposal)
            ready = {"action": "ready", "proposal_id": proposal["proposal_id"]}
            self.assertEqual(self.call("west", "POST", path, ready), proposal | {"confirmed": True})
            grouped = self.call("north", "POST", path, ready)
            self.assertEqual(grouped["status"], "grouped")
            self.assertEqual(grouped["party"]["leader_id"], self.roles["north"])
            self.assertEqual(grouped["party"]["destination"], "lab-annex")
            self.assertEqual(self.call("north", "POST", path, annex), grouped)

    def test_matchmaking_waits_and_two_roles_reach_the_same_annex_after_restart(self):
        path = "/world/matchmaking"
        with self.serve():
            self.call("anonymous", "GET", path, status=401)
            self.call("north", "GET", path, status=409)
            self.reach_annex("north", "west")
            self.enter("south")
            waiting = self.call("north", "POST", path, {"action": "join"})
            self.assertEqual(waiting["status"], "waiting")
            self.now += 30
            self.assertEqual(self.call("north", "POST", path, {"action": "join"}), waiting)
            chosen = self.call("west", "POST", path, {"action": "join"})
            self.assertEqual(chosen["status"], "grouped")
            self.assertEqual(chosen["party"]["leader_id"], self.roles["north"])
            self.assertEqual(self.call("north", "GET", path), chosen)
            self.assertEqual(self.call("south", "GET", path), {"status": "idle"})
            instance = self.command("north", "party_travel", "annex-gate")["instance"]
            self.assertEqual(self.command("west", "party_travel", "annex-gate")["instance"], instance)

        with self.serve():
            self.assertEqual(self.enter("west")["campaign"]["instance"], instance)
            self.assertEqual(self.call("west", "GET", path), chosen)

    def test_vault_match_waits_for_the_minimum_and_all_confirmations_before_entry(self):
        """Share one vault across the matched trio while keeping a fourth waiter separate."""
        path = "/world/matchmaking"
        join = {"action": "join", "destination": "lab-vault", "require_ready": True}
        vault = CONTENT["scenes"]["lab-vault"] | {"party_min_members": 3}
        scenes = CONTENT["scenes"] | {"lab-vault": vault}
        accounts = ACCOUNTS | {"east": "fourth-account-only-for-vault-match"}
        with patch.dict(CONTENT, {"scenes": scenes}), self.serve(accounts=accounts):
            for player in ACCOUNTS:
                self.reach_vault(player, "study-gate")
            self.enter("east")
            for player in ("north", "west"):
                self.assertEqual(self.call(player, "POST", path, join)["status"], "waiting")
            proposal = self.call("south", "POST", path, join)
            self.assertEqual(proposal["status"], "confirming")
            ready = {"action": "ready", "proposal_id": proposal["proposal_id"]}
            waiting = self.call("east", "POST", path, join)
            self.assertEqual(waiting["status"], "waiting")
            for player in ("west", "west", "north"):
                self.assertEqual(self.call(player, "POST", path, ready), proposal | {"confirmed": True})
            self.assertEqual(self.call("south", "GET", path), proposal)
            grouped = self.call("south", "POST", path, ready)
            self.assertEqual(grouped["party"]["leader_id"], self.roles["north"])
            self.assertEqual(len(grouped["party"]["members"]), 3)
            for player in ACCOUNTS:
                self.assertEqual(self.call(player, "GET", path), grouped)
            entries = [self.command(player, "party_travel", "study-gate") for player in ACCOUNTS]
            self.assertEqual(len({entry["instance"]["id"] for entry in entries}), 1)
            self.assertEqual(self.call("east", "GET", path), waiting)
        with self.serve(accounts=accounts):
            for player in ACCOUNTS:
                self.enter(player)
                self.assertEqual(self.world(player)["instance"]["id"], entries[0]["instance"]["id"])
            self.enter("east")
            self.assertEqual(self.call("east", "GET", path), {"status": "idle"})

    def test_matchmaking_waits_for_required_professions_without_reordering_waiters(self):
        """Keep incorrect compositions waiting until the required profession joins."""
        path = "/world/matchmaking"
        accounts = ACCOUNTS | {"east": "fourth-account-only-for-profession-match"}
        join = {"action": "join", "destination": "lab-vault", "require_ready": True}
        vault = CONTENT["scenes"]["lab-vault"]
        with (
            patch.dict(vault, party_min_members=3, party_match_professions={"2": 1, "4": 1}),
            self.serve(accounts=accounts),
        ):
            for player in accounts:
                self.enter(player)
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY, profession INTEGER)")
                database.executemany(
                    "INSERT INTO global_roles VALUES (?, ?)",
                    [
                        (self.roles[player], profession)
                        for player, profession in (("north", 2), ("west", 6), ("south", 6), ("east", 4))
                    ],
                )

            waiting = {}
            for player in ("north", "west", "south"):
                waiting[player] = self.call(player, "POST", path, join)
                self.assertEqual(waiting[player]["status"], "waiting")
                self.now += 1
            self.assertEqual(self.call("south", "POST", path, join), waiting["south"])
            proposal = self.call("east", "POST", path, join)
            self.assertEqual(proposal["status"], "confirming")
            self.assertEqual(self.call("south", "GET", path), waiting["south"])
            ready = {"action": "ready", "proposal_id": proposal["proposal_id"]}
            self.call("north", "POST", path, ready)
            self.call("west", "POST", path, ready)
            party = self.call("east", "POST", path, ready)["party"]
            self.assertEqual(party["leader_id"], self.roles["north"])
            self.assertCountEqual(
                [member["id"] for member in party["members"]],
                [self.roles[player] for player in ("north", "west", "east")],
            )
            self.assertEqual(self.call("south", "GET", path), waiting["south"])

    def test_matchmaking_can_take_a_qualified_alternate_from_a_waiting_account(self):
        """Fill each required profession using at most one character per account."""
        path = "/world/matchmaking"
        join = {"action": "join", "destination": "lab-vault"}
        vault = CONTENT["scenes"]["lab-vault"]
        with patch.dict(vault, party_min_members=3, party_match_professions={"2": 1, "4": 1}), self.serve():
            for player in ACCOUNTS:
                self.enter(player)
            alternate = self.call("west", "POST", "/characters", {"name": "westhealer"}, status=201)["id"]
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY, profession INTEGER)")
                database.executemany(
                    "INSERT INTO global_roles VALUES (?, ?)",
                    [
                        (self.roles["north"], 2),
                        (self.roles["west"], 6),
                        (alternate, 4),
                        (self.roles["south"], 2),
                    ],
                )

            self.assertEqual(self.call("north", "POST", path, join)["status"], "waiting")
            first_west = self.call("west", "POST", path, join)
            self.call("west", "POST", "/world/enter", {"character_id": alternate, "locale": "EN"})
            self.assertEqual(self.call("west", "POST", path, join)["status"], "waiting")
            party = self.call("south", "POST", path, join)["party"]
            self.assertCountEqual(
                [member["id"] for member in party["members"]], [self.roles["north"], alternate, self.roles["south"]]
            )
            self.enter("west")
            self.assertEqual(self.call("west", "GET", path), first_west)

    def test_matchmaking_rejects_bad_authored_profession_minima(self):
        """Fail to load an invalid profession or an impossible party size."""
        vault = CONTENT["scenes"]["lab-vault"]
        for minima, size in (({"invalid": 1}, 3), ({"2": True}, 3), ({"2": 2, "4": 2}, 3), ({"2": 2, "4": 1}, None)):
            profile = {"party_match_professions": minima}
            if size is not None:
                profile["party_max_members"] = size
            with (
                self.subTest(profile=profile),
                patch.dict(vault, profile),
                self.assertRaisesRegex(ValueError, "matchmaking profession"),
                self.serve(),
            ):
                self.fail("Server started with invalid matchmaking profession minima")

    def test_matchmaking_prefers_an_earlier_qualified_prefix_to_a_later_alternate(self):
        """Keep an earlier suitable applicant ahead of a later alternate."""
        from pwm.game.local_party import _profession_roster

        candidates = [(1, "north"), (2, "west"), (3, "south"), (4, "north")]
        with closing(sqlite3.connect(":memory:")) as database:
            database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY, profession INTEGER)")
            database.executemany("INSERT INTO global_roles VALUES (?, ?)", [(1, 6), (2, 6), (3, 2), (4, 2), (5, 4)])
            self.assertEqual(_profession_roster(database, candidates, 5, 3, {"2": 1, "4": 1}), [1, 3, 5])

    def test_last_match_member_failure_preserves_the_entire_proposal_for_retry(self):
        """Keep both earlier confirmations if the final membership write is skipped."""
        path = "/world/matchmaking"
        join = {"action": "join", "destination": "lab-vault", "require_ready": True}
        vault = CONTENT["scenes"]["lab-vault"] | {"party_min_members": 3}
        with patch.dict(CONTENT, {"scenes": CONTENT["scenes"] | {"lab-vault": vault}}), self.serve():
            for player in ACCOUNTS:
                self.enter(player)
                proposal = self.call(player, "POST", path, join)
            ready = {"action": "ready", "proposal_id": proposal["proposal_id"]}
            for player in ("north", "west"):
                self.call(player, "POST", path, ready)
            with closing(sqlite3.connect(self.database)) as database:
                database.execute(f"""
                    CREATE TRIGGER skip_last_member BEFORE INSERT ON party_members
                    WHEN NEW.character_id = {self.roles["south"]}
                    BEGIN SELECT RAISE(IGNORE); END
                """)
                self.assertEqual(self.call("south", "POST", path, ready, status=503), {"error": "storage_unavailable"})
                self.assertEqual(database.execute("SELECT COUNT(*) FROM parties").fetchone()[0], 0)
                database.execute("DROP TRIGGER skip_last_member")
            for player in ACCOUNTS:
                self.assertEqual(self.call(player, "GET", path), proposal | {"confirmed": player != "south"})
            result = self.call("south", "POST", path, ready)
            self.assertEqual(len(result["party"]["members"]), 3)

    def test_six_member_proposal_cancels_together_and_can_match_again_without_confirmation(self):
        """Withdraw every slot of one proposal while preserving an unrelated wait."""
        path = "/world/matchmaking"
        accounts = ACCOUNTS | {
            name: f"extended-queue-account-for-testing-{name}" for name in ("east", "hill", "lake", "arch")
        }
        players = tuple(accounts)[:6]
        join = {"action": "join", "destination": "lab-vault", "require_ready": True}
        vault = CONTENT["scenes"]["lab-vault"] | {"party_min_members": 6, "party_max_members": 6}
        with patch.dict(CONTENT, {"scenes": CONTENT["scenes"] | {"lab-vault": vault}}), self.serve(accounts=accounts):
            for player in accounts:
                self.enter(player)
            for player in players[:-1]:
                self.assertEqual(self.call(player, "POST", path, join)["status"], "waiting")
            proposal = self.call(players[-1], "POST", path, join)
            other = self.call("arch", "POST", path, join)
            cancel = {"action": "cancel", "proposal_id": proposal["proposal_id"]}
            self.assertEqual(self.call("hill", "POST", path, cancel), {"status": "idle"})
            for player in players:
                self.assertEqual(self.call(player, "GET", path), {"status": "idle"})
            for player in players:
                result = self.call(player, "POST", path, join | {"require_ready": False})
            self.assertEqual(len(result["party"]["members"]), 6)
            self.assertEqual(self.call("arch", "GET", path), other)

    def test_matchmaking_changes_waiting_destination_and_enters_one_matched_vault(self):
        """Match equal goals only and allow both roles through the vault entrances."""
        path = "/world/matchmaking"
        annex = {"action": "join", "require_ready": True, "destination": "lab-annex"}
        vault = annex | {"destination": "lab-vault"}
        with self.serve():
            self.reach_vault("north", "study-gate")
            self.reach_vault("west", "vault-gate")
            self.enter("south")
            self.assertEqual(
                self.call("north", "POST", path, vault | {"destination": "unknown"}, status=400),
                {"error": "invalid_matchmaking_request"},
            )
            north = self.call("north", "POST", path, vault)
            west = self.call("west", "POST", path, annex)
            south = self.call("south", "POST", path, annex | {"require_ready": False})
            for entry, destination in ((north, "lab-vault"), (west, "lab-annex"), (south, "lab-annex")):
                self.assertEqual((entry["status"], entry["destination"]), ("waiting", destination))
            self.now += 1
            self.assertEqual(self.call("north", "POST", path, vault), north)
            proposal = self.call("west", "POST", path, vault)
            self.assertEqual((proposal["status"], proposal["destination"]), ("confirming", "lab-vault"))
            self.assertEqual(self.call("north", "GET", path), proposal)
            self.assertEqual(self.call("south", "GET", path), south)
            self.assertEqual(
                self.call("west", "POST", path, annex, status=409), {"error": "match_proposal_destination_locked"}
            )
            ready = {"action": "ready", "proposal_id": proposal["proposal_id"]}
            self.assertEqual(self.call("north", "POST", path, ready), proposal | {"confirmed": True})

            self.assertEqual(self.call("north", "GET", path), proposal | {"confirmed": True})
            self.assertEqual(self.call("west", "GET", path), proposal)
            grouped = self.call("west", "POST", path, ready)
            self.assertEqual((grouped["status"], grouped["party"]["destination"]), ("grouped", "lab-vault"))
            self.assertEqual(self.call("north", "GET", path), grouped)
            self.assertEqual(self.call("south", "GET", path), south)

            for z in (3, 4):
                self.command("north", "move", [0, 0, z])
            before = self.world("north")
            self.assertEqual(
                self.command("north", "party_travel", "annex-gate", status=409), {"error": "match_destination_required"}
            )
            self.assertEqual(self.world("north"), before)
            opened = self.command("north", "party_travel", "study-gate")
            joined = self.command("west", "party_travel", "vault-gate")
            self.assertEqual((opened["scene"], joined["scene"]), ("lab-vault", "lab-vault"))
            for field in ("id", "deadline", "phase", "party_id"):
                self.assertEqual(opened["instance"][field], joined["instance"][field])
            self.assertEqual(self.call("south", "GET", path), south)

        with self.serve():
            self.assertEqual(self.enter("west")["campaign"]["instance"], joined["instance"])
            self.assertEqual(self.call("west", "GET", path), grouped)

    def test_equivalent_default_destination_retry_preserves_fifo(self):
        """Keep the original waiting position when a retry names the default destination."""
        path = "/world/matchmaking"
        join = {"action": "join", "require_ready": True}
        annex = join | {"destination": "lab-annex"}
        with self.serve():
            self.enter("north")
            self.enter("south")
            first = self.call("north", "POST", path, join)
            second_role = self.call("north", "POST", "/characters", {"name": "north2"}, status=201)["id"]
            status, session = request(self.port, "POST", "/session", TEST_KEY)
            self.assertEqual(status, 201)
            self.tokens["north2"] = session["token"]
            status, _ = request(
                self.port, "POST", "/world/enter", self.tokens["north2"], {"character_id": second_role, "locale": "EN"}
            )
            self.assertEqual(status, 200)
            self.call("north2", "POST", path, annex)
            status, session = request(self.port, "POST", "/session", TEST_KEY)
            self.assertEqual(status, 201)
            self.tokens["north"] = session["token"]
            self.enter("north")
            repeated = self.call("north", "POST", path, annex)
            self.assertEqual((repeated["status"], repeated["expires_at"]), (first["status"], first["expires_at"]))
            proposal = self.call("south", "POST", path, annex)
            self.assertEqual(proposal["status"], "confirming")
            north_status = self.call("north", "GET", path)
            self.assertEqual(north_status["status"], "confirming")
            self.assertEqual(north_status["proposal_id"], proposal["proposal_id"])

    def test_legacy_annex_join_can_replay_an_explicit_annex_proposal(self):
        """Treat an omitted destination as annex when a waiter repeats a join."""
        path = "/world/matchmaking"
        join = {"action": "join", "require_ready": True}
        with self.serve():
            self.enter("north")
            self.enter("west")
            waiting = self.call("north", "POST", path, join)
            self.assertNotIn("destination", waiting)
            proposal = self.call("west", "POST", path, join | {"destination": "lab-annex"})
            self.assertEqual((proposal["status"], proposal["destination"]), ("confirming", "lab-annex"))
            self.assertEqual(self.call("north", "POST", path, join), proposal)

    def test_matchmaking_keeps_first_waiter_when_membership_commit_fails(self):
        """Keep the waiting role when both writes succeed but SQLite rejects their commit."""
        path = "/world/matchmaking"
        join = {"action": "join"}
        with self.serve():
            for name in ("north", "west"):
                self.enter(name)
            waiting = self.call("north", "POST", path, join)
            self.assertEqual(waiting["status"], "waiting")
            with closing(sqlite3.connect(self.database)) as database:
                database.executescript(f"""
                    CREATE TABLE match_commit_failure (
                        character_id INTEGER REFERENCES characters(id) DEFERRABLE INITIALLY DEFERRED
                    );
                    CREATE TRIGGER break_match_commit AFTER INSERT ON party_members
                    WHEN NEW.character_id = {self.roles["west"]}
                    BEGIN INSERT INTO match_commit_failure VALUES (-1); END;
                """)
            self.assertEqual(self.call("west", "POST", path, join, status=503), {"error": "storage_unavailable"})
            self.assertEqual(self.call("north", "GET", path), waiting)
            self.assertEqual(self.call("west", "GET", path), {"status": "idle"})
            for name in ("north", "west"):
                self.assertIsNone(self.party(name)["party"])
            with closing(sqlite3.connect(self.database)) as database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM parties").fetchone()[0], 0)
                self.assertEqual(database.execute("SELECT COUNT(*) FROM match_commit_failure").fetchone()[0], 0)
                database.execute("DROP TRIGGER break_match_commit")
            matched = self.call("west", "POST", path, join)
            self.assertEqual(matched["status"], "grouped")
            self.assertEqual(matched["party"]["leader_id"], self.roles["north"])
            self.assertEqual(
                [member["id"] for member in matched["party"]["members"]], [self.roles["north"], self.roles["west"]]
            )
            self.assertEqual(self.call("north", "GET", path), matched)

    def test_matchmaking_excludes_cancelled_expired_and_manually_grouped_roles(self):
        path = "/world/matchmaking"
        join = {"action": "join"}
        with self.serve():
            for name in ACCOUNTS:
                self.enter(name)
            self.call("north", "POST", path, {"action": "bad"}, status=400)
            self.call("north", "POST", path, join)
            self.assertEqual(self.call("north", "POST", path, {"action": "cancel"}), {"status": "idle"})
            expires_at = self.call("west", "POST", path, join)["expires_at"]
            self.now = expires_at
            self.assertEqual(self.call("west", "GET", path), {"status": "expired"})
            self.assertEqual(self.call("south", "POST", path, join)["status"], "waiting")
            group = self.join_party("west", "south")
            self.assertEqual(self.call("south", "GET", path)["party"]["id"], group)
            self.leave("south", group)
            self.assertEqual(self.call("south", "GET", path), {"status": "idle"})
            self.assertEqual(self.call("north", "POST", path, join)["status"], "waiting")
            selected = self.call("south", "POST", path, join)["party"]
            self.assertEqual({role["id"] for role in selected["members"]}, {self.roles["north"], self.roles["south"]})

    def test_matchmaking_excludes_own_account_and_matches_only_one_simultaneous_partner(self):
        path = "/world/matchmaking"
        join = {"action": "join"}
        with self.serve():
            for name in ACCOUNTS:
                self.enter(name)
            waiting = self.call("north", "POST", path, join)
            other_role = self.call("north", "POST", "/characters", {"name": "north2"}, status=201)["id"]
            status, session = request(self.port, "POST", "/session", ACCOUNTS["north"])
            self.assertEqual(status, 201, session)
            token = session["token"]
            status, entered = request(
                self.port,
                "POST",
                "/world/enter",
                token,
                {"character_id": other_role, "locale": "EN"},
            )
            self.assertEqual(status, 200, entered)
            status, other_waiting = request(self.port, "POST", path, token, join)
            self.assertEqual((status, other_waiting), (200, waiting))
            status, cancelled = request(self.port, "POST", path, token, {"action": "cancel"})
            self.assertEqual((status, cancelled), (200, {"status": "idle"}))
            attempts = together(
                lambda: request(self.port, "POST", path, self.tokens["west"], join),
                lambda: request(self.port, "POST", path, self.tokens["south"], join),
            )
            self.assertEqual([status for status, _ in attempts], [200, 200])
            self.assertCountEqual([state["status"] for _, state in attempts], ["grouped", "waiting"])
            group = next(state for _, state in attempts if state["status"] == "grouped")
            status, session = request(self.port, "POST", "/session", ACCOUNTS["north"])
            self.assertEqual(status, 201, session)
            self.tokens["north"] = session["token"]
            self.enter("north")
            self.assertEqual(self.call("north", "GET", path), group)
            self.assertEqual(group["party"]["leader_id"], self.roles["north"])
            self.assertEqual(len(group["party"]["members"]), 2)

    def test_explicit_signout_withdraws_ready_offer_but_reauthentication_keeps_it(self):
        """Invalidate both sides of a signed-out role's offer without changing FIFO."""
        path = "/world/matchmaking"
        join = {"action": "join", "require_ready": True}
        with self.serve():
            for name in ACCOUNTS:
                self.enter(name)
            self.call("north", "POST", path, join)
            offer = self.call("west", "POST", path, join)
            self.assertEqual(offer["status"], "confirming")
            ready = {"action": "ready", "proposal_id": offer["proposal_id"]}
            confirmed = self.call("north", "POST", path, ready)
            self.assertTrue(confirmed["confirmed"])
            waiting = self.call("south", "POST", path, join)
            self.assertEqual(waiting["status"], "waiting")

            old_token = self.tokens["north"]
            status, new_session = request(self.port, "POST", "/session", ACCOUNTS["north"])
            self.assertEqual(status, 201, new_session)
            self.tokens["north"] = new_session["token"]
            self.assertEqual(request(self.port, "GET", path, old_token)[0], 401)
            self.enter("north")
            self.assertEqual(self.call("north", "GET", path), confirmed)
            self.assertEqual(self.call("west", "GET", path), offer)

            self.assertEqual(self.call("north", "DELETE", "/session"), {"status": "signed_out"})
            self.call("north", "GET", path, status=401)
            self.assertEqual(self.call("west", "GET", path), {"status": "idle"})
            self.assertEqual(
                self.call("west", "POST", path, ready, status=409), {"error": "match_proposal_unavailable"}
            )
            self.assertEqual(self.call("south", "GET", path), waiting)
            status, new_session = request(self.port, "POST", "/session", ACCOUNTS["north"])
            self.assertEqual(status, 201, new_session)
            self.tokens["north"] = new_session["token"]
            self.enter("north")
            self.assertEqual(self.call("north", "GET", path), {"status": "idle"})
            self.assertEqual(
                self.call("north", "POST", path, ready, status=409), {"error": "match_proposal_unavailable"}
            )
            with closing(sqlite3.connect(self.database)) as database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM parties").fetchone()[0], 0)

            self.now += 1
            replacement = self.call("west", "POST", path, join)
            self.assertEqual(replacement["status"], "confirming")
            self.assertNotEqual(replacement["proposal_id"], offer["proposal_id"])
            self.assertEqual(self.call("south", "GET", path), replacement)
            new_ready = {"action": "ready", "proposal_id": replacement["proposal_id"]}
            self.assertTrue(self.call("west", "POST", path, new_ready)["confirmed"])
            grouped = self.call("south", "POST", path, new_ready)
            self.assertEqual(grouped["status"], "grouped")
            self.assertEqual(grouped["party"]["leader_id"], self.roles["south"])
            self.assertEqual(self.call("west", "GET", path), grouped)
            self.assertCountEqual(
                [member["id"] for member in grouped["party"]["members"]], [self.roles["west"], self.roles["south"]]
            )

    def test_explicit_signout_removes_waiting_role_before_the_next_match(self):
        """Exclude an unmatched role from later immediate matchmaking after sign-out."""
        path = "/world/matchmaking"
        join = {"action": "join"}
        with self.serve():
            self.enter("north")
            self.enter("west")
            self.assertEqual(self.call("north", "POST", path, join)["status"], "waiting")
            self.assertEqual(self.call("north", "DELETE", "/session"), {"status": "signed_out"})
            self.assertEqual(self.call("west", "POST", path, join)["status"], "waiting")
            self.assertIsNone(self.party("west")["party"])

    def test_matchmaking_discards_pending_roles_and_confirmation_on_restart(self):
        """Discard waiting and confirming entries, and reject the previous proposal ID."""
        path = "/world/matchmaking"
        join = {"action": "join", "require_ready": True}
        with self.serve():
            self.reach_annex("north", "west")
            self.enter("south")
            self.assertEqual(self.call("south", "POST", path, {"action": "join"})["status"], "waiting")
            self.assertEqual(self.call("north", "POST", path, join)["status"], "waiting")
            self.call("north", "POST", path, {"action": "join"}, status=409)
            offered = self.call("west", "POST", path, join)
            self.assertEqual(offered["status"], "confirming")
            self.assertLess(offered["proposal_id"], 2**53)
            self.assertEqual(offered["expires_at"], self.now + 30)
            self.assertEqual(self.call("north", "GET", path), offered)
            self.assertEqual(self.call("south", "GET", path)["status"], "waiting")
            ready = {"action": "ready", "proposal_id": offered["proposal_id"]}
            self.call("south", "POST", path, ready, status=409)
            confirmed = self.call("north", "POST", path, ready)
            self.assertEqual(confirmed, {**offered, "confirmed": True})
            self.assertEqual(self.call("north", "POST", path, ready), confirmed)
            self.assertEqual(self.call("west", "GET", path), offered)
            self.assertIsNone(self.party("north")["party"])
            self.assertIsNone(self.party("west")["party"])
            self.command("north", "party_travel", "annex-gate", status=409)

        with self.serve():
            for name in ACCOUNTS:
                self.enter(name)
                self.assertEqual(self.call(name, "GET", path), {"status": "idle"})
            self.call("north", "POST", path, join)
            next_offer = self.call("west", "POST", path, join)
            self.assertNotEqual(next_offer["proposal_id"], offered["proposal_id"])
            self.assertEqual(
                self.call("west", "POST", path, ready, status=409), {"error": "match_proposal_unavailable"}
            )
            self.assertEqual(self.call("north", "GET", path), next_offer)
            self.assertEqual(self.call("west", "GET", path), next_offer)
            ready = {"action": "ready", "proposal_id": next_offer["proposal_id"]}
            self.assertTrue(self.call("north", "POST", path, ready)["confirmed"])
            grouped = self.call("west", "POST", path, ready)
            self.assertEqual(grouped["status"], "grouped")
            self.assertEqual(grouped["party"]["leader_id"], self.roles["north"])
            self.assertEqual(self.call("north", "GET", path), grouped)
            instance = self.command("north", "party_travel", "annex-gate")["instance"]
            self.assertEqual(self.command("west", "party_travel", "annex-gate")["instance"], instance)

    def test_matchmaking_expired_confirmation_cannot_bind_to_the_next_proposal(self):
        path = "/world/matchmaking"
        join = {"action": "join", "require_ready": True}
        with self.serve():
            for name in ("north", "west"):
                self.enter(name)
            self.call("north", "POST", path, join)
            first = self.call("west", "POST", path, join)
            stale = {"action": "ready", "proposal_id": first["proposal_id"]}
            self.call("north", "POST", path, stale)
            self.now = first["expires_at"]
            self.call("west", "POST", path, stale, status=409)
            self.assertEqual(self.call("north", "GET", path), {"status": "expired"})
            self.assertEqual(self.call("west", "GET", path), {"status": "expired"})
            self.assertEqual(self.call("north", "POST", path, join)["status"], "waiting")
            second = self.call("west", "POST", path, join)
            self.assertNotEqual(second["proposal_id"], first["proposal_id"])
            self.call("north", "POST", path, stale, status=409)
            self.call("north", "POST", path, {"action": "cancel", "proposal_id": first["proposal_id"]}, status=409)
            self.call("west", "POST", path, {"action": "cancel"}, status=409)
            self.assertEqual(self.call("north", "GET", path), second)
            cancel = {"action": "cancel", "proposal_id": second["proposal_id"]}
            self.assertEqual(self.call("west", "POST", path, cancel), {"status": "idle"})
            self.assertEqual(self.call("north", "GET", path), {"status": "idle"})

    def test_matchmaking_expired_proposal_can_be_cancelled_before_retry(self):
        """Withdraw the expired offer and match the retry to another account."""
        path = "/world/matchmaking"
        join = {"action": "join", "require_ready": True}
        with self.serve():
            for name in ACCOUNTS:
                self.enter(name)
            self.call("north", "POST", path, join)
            first = self.call("west", "POST", path, join)
            stale = {"action": "ready", "proposal_id": first["proposal_id"]}
            cancel = {**stale, "action": "cancel"}
            self.assertTrue(self.call("north", "POST", path, stale)["confirmed"])

            self.now = first["expires_at"]
            self.assertEqual(
                self.call("west", "POST", path, stale, status=409), {"error": "match_proposal_unavailable"}
            )
            self.assertEqual(self.call("north", "GET", path), {"status": "expired"})
            self.assertEqual(self.call("west", "GET", path), {"status": "expired"})

            alternate = self.call("west", "POST", "/characters", {"name": "west2"}, status=201)["id"]
            self.call("west", "POST", "/world/enter", {"character_id": alternate, "locale": "EN"})
            self.assertEqual(
                self.call("west", "POST", path, cancel, status=409), {"error": "match_proposal_unavailable"}
            )
            self.enter("west")
            self.assertEqual(self.call("west", "POST", path, cancel), {"status": "idle"})
            self.assertEqual(self.call("north", "GET", path), {"status": "idle"})

            self.assertEqual(self.call("west", "POST", path, join)["status"], "waiting")
            self.call("west", "POST", "/world/enter", {"character_id": alternate, "locale": "EN"})
            self.assertEqual(self.call("west", "POST", path, join)["status"], "waiting")
            second = self.call("south", "POST", path, join)
            self.assertEqual(second["status"], "confirming")
            self.assertNotEqual(second["proposal_id"], first["proposal_id"])
            self.assertEqual(self.call("west", "GET", path)["status"], "waiting")
            self.enter("west")
            self.call("west", "POST", path, stale, status=409)
            self.call("west", "POST", path, cancel, status=409)
            self.assertEqual(self.call("west", "GET", path), second)

            ready = {"action": "ready", "proposal_id": second["proposal_id"]}
            self.assertTrue(self.call("south", "POST", path, ready)["confirmed"])
            grouped = self.call("west", "POST", path, ready)
            self.assertEqual(grouped["status"], "grouped")
            self.assertEqual(self.call("south", "GET", path), grouped)
            self.assertCountEqual(
                [member["id"] for member in grouped["party"]["members"]], [self.roles["west"], self.roles["south"]]
            )
            self.call("west", "POST", path, ready, status=409)
            self.assertEqual(self.call("north", "GET", path), {"status": "idle"})
            with closing(sqlite3.connect(self.database)) as database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM parties").fetchone()[0], 1)

    def test_matchmaking_manual_admission_closes_both_pending_entries(self):
        path = "/world/matchmaking"
        join = {"action": "join", "require_ready": True}
        with self.serve():
            for name in ACCOUNTS:
                self.enter(name)
            self.call("north", "POST", path, join)
            offered = self.call("west", "POST", path, join)
            stale = {"action": "ready", "proposal_id": offered["proposal_id"]}
            self.call("west", "POST", path, stale)
            manual_group = self.join_party("south", "north")
            self.assertEqual(self.call("north", "GET", path)["party"]["id"], manual_group)
            self.assertEqual(self.call("west", "GET", path), {"status": "idle"})
            self.call("west", "POST", path, stale, status=409)
            self.leave("north", manual_group)
            self.assertEqual(self.call("north", "GET", path), {"status": "idle"})

    def test_matchmaking_second_confirmation_can_be_retried_after_failed_membership(self):
        path = "/world/matchmaking"
        join = {"action": "join", "require_ready": True}
        with self.serve():
            for name in ("north", "west"):
                self.enter(name)
            self.call("north", "POST", path, join)
            offered = self.call("west", "POST", path, join)
            ready = {"action": "ready", "proposal_id": offered["proposal_id"]}
            confirmed = self.call("north", "POST", path, ready)
            with closing(sqlite3.connect(self.database)) as database:
                database.execute(f"""
                    CREATE TRIGGER skip_ready_membership BEFORE INSERT ON party_members
                    WHEN NEW.character_id = {self.roles["west"]}
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            self.call("west", "POST", path, ready, status=503)
            self.assertEqual(self.call("north", "GET", path), confirmed)
            self.assertEqual(self.call("west", "GET", path), offered)
            self.assertIsNone(self.party("north")["party"])
            self.assertIsNone(self.party("west")["party"])
            with closing(sqlite3.connect(self.database)) as database:
                database.execute("DROP TRIGGER skip_ready_membership")
            self.assertEqual(self.call("west", "POST", path, ready)["status"], "grouped")
            self.call("west", "POST", path, ready, status=409)
            with closing(sqlite3.connect(self.database)) as database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM parties").fetchone()[0], 1)

    def test_concurrent_final_ready_and_cancel_settle_once_across_relogin(self):
        """Settle a final confirmation racing cancellation for the same proposal."""
        path = "/world/matchmaking"
        join = {"action": "join", "require_ready": True}
        with self.serve():
            self.reach_annex("north", "west")
            self.call("north", "POST", path, join)
            proposal = self.call("west", "POST", path, join)
            ready = {"action": "ready", "proposal_id": proposal["proposal_id"]}
            cancel = {"action": "cancel", "proposal_id": proposal["proposal_id"]}
            confirmed = self.call("north", "POST", path, ready)
            self.assertTrue(confirmed["confirmed"])

            cancelled, final_ready = together(
                lambda: request(self.port, "POST", path, self.tokens["north"], cancel),
                lambda: request(self.port, "POST", path, self.tokens["west"], ready),
            )

            if cancelled == (200, {"status": "idle"}):
                self.assertEqual(final_ready, (409, {"error": "match_proposal_unavailable"}))
                expected_status = {"status": "idle"}
                expected_party = None
            else:
                self.assertEqual(cancelled, (409, {"error": "match_proposal_unavailable"}))
                self.assertEqual(final_ready[0], 200)
                self.assertEqual(final_ready[1]["status"], "grouped")
                expected_status = final_ready[1]
                expected_party = final_ready[1]["party"]

            for player in ("north", "west"):
                status, session = request(self.port, "POST", "/session", ACCOUNTS[player])
                self.assertEqual(status, 201, session)
                self.tokens[player] = session["token"]
                self.enter(player)
                self.assertEqual(self.call(player, "GET", path), expected_status)
                self.assertEqual(self.party(player)["party"], expected_party)
                self.call(player, "POST", path, ready, status=409)
                self.call(player, "POST", path, cancel, status=409)

            with closing(sqlite3.connect(self.database)) as database:
                party_rows = database.execute("SELECT id FROM parties").fetchall()
                if expected_party is None:
                    self.assertEqual(party_rows, [])
                else:
                    self.assertEqual(party_rows, [(expected_party["id"],)])
                    instances = database.execute(
                        """
                        SELECT id FROM party_instances WHERE party_id = ? AND status = 'active'
                    """,
                        (expected_party["id"],),
                    ).fetchall()
                    self.assertEqual(instances, [])

            if expected_party is not None:
                opened = self.command("north", "party_travel", "annex-gate")["instance"]
                joined = self.command("west", "party_travel", "annex-gate")["instance"]
                self.assertEqual(joined, opened)
                with closing(sqlite3.connect(self.database)) as database:
                    instances = database.execute(
                        "SELECT id FROM party_instances WHERE party_id = ?",
                        (expected_party["id"],),
                    ).fetchall()
                    self.assertEqual(instances, [(opened["id"],)])

    def test_legacy_matchmaking_table_is_discarded_on_upgrade(self):
        """Drop the old persistent queue while allowing roles to submit fresh requests."""
        path = "/world/matchmaking"
        join = {"action": "join"}
        with self.serve():
            self.enter("north")
            self.enter("west")
        with closing(sqlite3.connect(self.database)) as database, database:
            database.execute("""
                CREATE TABLE IF NOT EXISTS party_match_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    character_id INTEGER NOT NULL UNIQUE REFERENCES characters (id),
                    expires_at INTEGER NOT NULL
                )
            """)
            database.execute(
                "INSERT INTO party_match_queue (character_id, expires_at) VALUES (?, ?)",
                (self.roles["north"], self.now + 60),
            )
        with self.serve():
            self.enter("north")
            self.enter("west")
            self.assertEqual(self.call("north", "GET", path), {"status": "idle"})
            self.assertEqual(self.call("north", "POST", path, join)["status"], "waiting")
            self.assertEqual(self.call("west", "POST", path, join)["status"], "grouped")
            with closing(sqlite3.connect(self.database)) as database:
                self.assertIsNone(
                    database.execute(
                        "SELECT name FROM sqlite_schema WHERE name = 'party_match_queue'",
                    ).fetchone()
                )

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
            self.act("north", "leave", party_id, status=400)
            self.assertIsNone(self.leave("north", party_id)["party"])
            self.assertEqual(self.party("west")["party"]["leader_id"], self.roles["west"])
            self.act("west", "invite", self.roles["south"])
            invite = self.party("south")["invitations"][0]
            self.now = invite["expires_at"]
            self.assertEqual(self.party("west")["outgoing_invitations"], [])
            self.assertEqual(self.party("south")["invitations"], [])
            self.assertEqual(
                self.act("west", "cancel_invite", invite["id"], status=409), {"error": "invitation_not_pending"}
            )
            self.act("south", "accept", invite["id"], status=409)
            self.assertIsNone(self.leave("west", party_id)["party"])
            new_party = self.act("west", "invite", self.roles["south"])["party"]
            self.assertNotEqual(new_party["id"], party_id)
            self.leave("west", party_id, status=409)
            self.act("south", "accept", invite["id"], status=409)
            self.assertIsNone(self.party("south")["party"])

    def test_party_leader_can_hand_over_control_without_leaving(self):
        """Transfer admission and rally control while preserving the original roster."""
        with self.serve():
            for name in ACCOUNTS:
                self.enter(name)
            party_id = self.join_party("north", "west")
            original = self.party("north")["party"]
            memberships = {name: self.party(name)["membership_id"] for name in ("north", "west")}
            rally = self.act("north", "rally")["rally"]
            self.act("north", "invite", self.roles["south"])
            invitation = self.party("south")["invitations"][0]
            self.act("south", "apply_to_join", party_id)
            application = self.party("north")["join_requests"][0]
            revision_query = "SELECT leadership_revision FROM parties WHERE id = ?"
            with closing(sqlite3.connect(self.database)) as database:
                original_revision = database.execute(revision_query, (party_id,)).fetchone()

            def transfer(actor, target, status=200, membership=None):
                return self.act(
                    actor,
                    "transfer_leadership",
                    self.roles[target],
                    status=status,
                    membership_id=membership if membership is not None else memberships[actor],
                )

            self.assertEqual(transfer("west", "north", 403), {"error": "leader_required"})
            self.assertEqual(transfer("north", "west", 409, "0" * 32), {"error": "party_changed"})
            self.assertEqual(transfer("north", "south", 409), {"error": "member_required"})
            for operation in ("UPDATE OF leader_id ON parties", "DELETE ON party_invites", "DELETE ON party_rallies"):
                with self.subTest(operation=operation):
                    with closing(sqlite3.connect(self.database)) as database, database:
                        database.execute(f"""
                            CREATE TRIGGER skip_leadership BEFORE {operation}
                            BEGIN SELECT RAISE(IGNORE); END
                        """)
                    try:
                        self.assertEqual(transfer("north", "west", 503), {"error": "storage_unavailable"})
                        self.assertEqual(self.party("north")["party"], original)
                        self.assertEqual(self.party("west")["rally"], rally)
                        self.assertEqual(self.party("south")["invitations"], [invitation])
                        with closing(sqlite3.connect(self.database)) as database:
                            self.assertEqual(
                                database.execute(revision_query, (party_id,)).fetchone(), original_revision
                            )
                    finally:
                        with closing(sqlite3.connect(self.database)) as database, database:
                            database.execute("DROP TRIGGER skip_leadership")

            expected = {**original, "leader_id": self.roles["west"]}
            self.assertEqual(transfer("north", "west")["party"], expected)
            self.assertEqual(transfer("north", "west", 403), {"error": "leader_required"})
            self.assertEqual(self.party("west")["party"], expected)
            self.assertEqual(self.party("south")["invitations"], [])
            self.assertEqual(self.party("west")["join_requests"], [application])
            self.assertNotIn("join_requests", self.party("north"))
            self.assertNotIn("rally", self.party("west"))
            self.assertEqual(self.act("north", "rally", status=403), {"error": "leader_required"})

        with self.serve():
            self.enter("north")
            self.enter("west")
            self.assertEqual(self.party("west")["party"], expected)
            self.assertEqual(self.party("west")["join_requests"], [application])
            for name, membership in memberships.items():
                self.assertEqual(self.party(name)["membership_id"], membership)
            self.assertEqual(self.act("west", "rally")["rally"]["leader_id"], self.roles["west"])

    def test_party_rally_uses_the_leader_position_and_expires_at_its_deadline(self):
        """Publish the current leader's position without moving any member."""
        with self.serve():
            for name in ACCOUNTS:
                self.enter(name)
            self.join_party("north", "west")
            position = self.command("north", "move", [1, 0, 0])["position"]
            stationary = self.world("west")
            first = self.act("north", "rally")["rally"]
            self.assertEqual(
                first,
                {
                    "leader_id": self.roles["north"],
                    "scene": "lab-entry",
                    "instance_id": None,
                    "position": position,
                    "expires_at": self.now + 30,
                },
            )
            self.assertEqual(self.party("west")["rally"], first)
            self.assertEqual(self.world("west"), stationary)
            self.assertNotIn("rally", self.party("south"))
            self.assertEqual(self.act("west", "rally", status=403), {"error": "leader_required"})
            self.act("north", "rally", status=400, position=[2, 0, 0])
            self.assertEqual(self.party("west")["rally"], first)

            self.now += 1
            second = self.act("north", "rally")["rally"]
            self.assertEqual(second["expires_at"], first["expires_at"] + 1)

        with self.serve():
            self.enter("north")
            self.enter("west")
            self.now = second["expires_at"] - 1
            self.assertEqual(self.party("west")["rally"], second)
            self.now += 1
            self.assertNotIn("rally", self.party("west"))
            self.assertEqual(self.world("west"), stationary)

    def test_rally_scope_follows_the_active_instance_and_current_leader(self):
        """Hide a rally from another copy, after completion and after leadership changes."""
        with self.serve():
            self.reach_annex("north", "west", "south")
            party_id = self.join_party("north", "west")
            solo = self.command("west", "travel", "annex-gate")["instance"]
            shared = self.command("north", "party_travel", "annex-gate")["instance"]
            self.assertNotEqual(solo["id"], shared["id"])
            self.command("north", "move", [1, 0, 0])
            called = self.act("north", "rally")["rally"]
            self.assertEqual(called["instance_id"], shared["id"])
            self.assertNotIn("rally", self.party("west"))
            self.assertNotIn("rally", self.party("south"))
            self.command("west", "travel", "annex-exit")
            self.command("west", "party_travel", "annex-gate")
            self.assertEqual(self.party("west")["rally"], called)
            self.assertEqual(self.world("west")["position"], [0, 0, 0])

            self.command("north", "use_skill", "annex-guard", skill="strike")
            self.assertNotIn("rally", self.party("west"))
            self.command("north", "travel", "annex-exit")
            self.command("west", "travel", "annex-exit")
            previous_leader = self.act("north", "rally")["rally"]
            self.assertEqual(self.party("west")["rally"], previous_leader)
            self.leave("north", party_id)
            self.assertNotIn("rally", self.party("north"))
            self.assertNotIn("rally", self.party("west"))
            self.assertEqual(self.act("west", "rally")["rally"]["leader_id"], self.roles["west"])

    def test_rally_disappears_when_its_instance_expires(self):
        """Use the instance deadline even before either role refreshes its campaign."""
        with self.serve():
            self.reach_annex("north", "west")
            self.join_party("north", "west")
            old_copy = self.command("north", "party_travel", "annex-gate")["instance"]
            self.command("west", "party_travel", "annex-gate")
            self.now = old_copy["deadline"] - 1
            rally = self.act("north", "rally")["rally"]
            self.assertEqual(self.party("west")["rally"], rally)

            self.now += 1
            self.assertLess(self.now, rally["expires_at"])
            self.assertNotIn("rally", self.party("north"))
            self.assertNotIn("rally", self.party("west"))
            self.assertIsNone(self.world("north")["instance"])
            self.assertIsNone(self.world("west")["instance"])
            new_copy = self.command("north", "party_travel", "annex-gate")["instance"]
            self.assertNotEqual(new_copy["id"], old_copy["id"])
            self.command("west", "party_travel", "annex-gate")
            self.assertNotIn("rally", self.party("north"))
            self.assertNotIn("rally", self.party("west"))

    def test_join_request_is_private_and_supports_rejoining_after_a_decline(self):
        """Restore a pending request and admit only the applicant the leader approves."""
        with self.serve():
            for name in ACCOUNTS:
                self.enter(name)
            created = self.act("north", "invite", self.roles["west"])["party"]
            party_id = created["id"]
            (invitation,) = self.party("west")["invitations"]
            first = self.act("west", "accept", invitation["id"])
            self.leave("west", party_id)

            (pending,) = self.act("west", "apply_to_join", party_id)["join_requests"]
            self.assertEqual(pending["applicant_id"], self.roles["west"])
            self.assertEqual(pending["party_id"], party_id)
            self.assertEqual(self.act("west", "apply_to_join", party_id)["join_requests"], [pending])
            self.assertEqual(self.party("north")["join_requests"], [pending])
            self.assertNotIn("join_requests", self.party("south"))
            self.act("south", "accept_join_request", pending["id"], status=409)
            self.assertIsNone(self.party("west")["party"])
            self.assertEqual(self.party("north")["join_requests"], [pending])

        with self.serve():
            for name in ACCOUNTS:
                self.enter(name)
            self.assertEqual(self.party("west")["join_requests"], [pending])
            self.now = pending["expires_at"]
            self.act("north", "accept_join_request", pending["id"], status=409)
            self.assertNotIn("join_requests", self.party("west"))
            (declined,) = self.act("west", "apply_to_join", party_id)["join_requests"]
            self.assertNotEqual(declined["id"], pending["id"])
            self.act("north", "decline_join_request", declined["id"])
            self.assertIsNone(self.party("west")["party"])
            (renewed,) = self.act("west", "apply_to_join", party_id)["join_requests"]
            self.act("north", "accept_join_request", declined["id"], status=409)
            self.assertEqual(self.party("west")["join_requests"], [renewed])
            self.act("north", "invite", self.roles["west"])
            (parallel_invite,) = self.party("west")["invitations"]
            joined = self.act("north", "accept_join_request", renewed["id"])["party"]
            self.assertEqual(joined, first["party"])
            self.act("west", "accept", parallel_invite["id"], status=409)
            self.assertEqual(self.party("west")["invitations"], [])

        with self.serve():
            self.enter("north")
            self.enter("west")
            rejoined = self.party("west")
            self.assertEqual(rejoined["party"], joined)
            self.assertNotEqual(rejoined["membership_id"], first["membership_id"])
            self.assertNotIn("join_requests", rejoined)
            self.assertEqual(self.party("north")["party"], joined)

    def test_only_the_current_leader_may_decide_a_join_request(self):
        """Keep a pending request available to the new leader and preserve its accepted member."""
        with self.serve():
            for name in ACCOUNTS:
                self.enter(name)
            party_id = self.act("north", "invite", self.roles["west"])["party"]["id"]
            (invitation,) = self.party("west")["invitations"]
            (original_request,) = self.act("west", "apply_to_join", party_id)["join_requests"]
            self.act("west", "accept", invitation["id"])
            self.act("north", "accept_join_request", original_request["id"], status=409)
            self.assertNotIn("join_requests", self.party("north"))
            (pending,) = self.act("south", "apply_to_join", party_id)["join_requests"]
            self.assertNotIn("join_requests", self.party("west"))
            self.act("west", "decline_join_request", pending["id"], status=409)
            self.leave("north", party_id)
            self.assertNotIn("join_requests", self.party("north"))
            self.act("north", "decline_join_request", pending["id"], status=409)
            self.assertEqual(self.party("west")["join_requests"], [pending])
            self.act("west", "accept_join_request", pending["id"])
            admitted = self.party("south")
            self.assertEqual(admitted["party"]["leader_id"], self.roles["west"])
            self.assertEqual(admitted["party"], self.party("west")["party"])
            self.act("north", "decline_join_request", pending["id"], status=409)
            self.assertEqual(self.party("south"), admitted)

    def test_join_request_and_invitation_cannot_admit_one_role_to_two_parties(self):
        """Resolve competing applications and invitations with one membership."""
        with self.serve():
            for name in ACCOUNTS:
                self.enter(name)
            north = self.act("north", "invite", self.roles["west"])["party"]
            south = self.act("south", "invite", self.roles["west"])["party"]
            competing = next(
                invite for invite in self.party("west")["invitations"] if invite["party_id"] == south["id"]
            )
            (pending,) = self.act("west", "apply_to_join", north["id"])["join_requests"]
            self.assertEqual(
                self.act("south", "accept_join_request", pending["id"], status=409),
                {"error": "join_request_not_pending"},
            )
            self.assertEqual(self.party("north")["join_requests"], [pending])
            application, invited = together(
                lambda: request(
                    self.port,
                    "POST",
                    "/world/party",
                    self.tokens["north"],
                    {
                        "character_id": self.roles["north"],
                        "action": "accept_join_request",
                        "target": pending["id"],
                    },
                ),
                lambda: request(
                    self.port,
                    "POST",
                    "/world/party",
                    self.tokens["west"],
                    {
                        "character_id": self.roles["west"],
                        "action": "accept",
                        "target": competing["id"],
                    },
                ),
            )
            self.assertEqual(sorted([application[0], invited[0]]), [200, 409])
            accepted = application[1]["party"] if application[0] == 200 else invited[1]["party"]
            membership = self.party("west")
            self.assertEqual(membership["party"], accepted)
            self.assertEqual(membership["invitations"], [])
            self.assertNotIn("join_requests", membership)
            self.assertNotIn("join_requests", self.party("north"))
            self.assertEqual(self.party("north")["outgoing_invitations"], [])
            self.assertEqual(self.party("south")["outgoing_invitations"], [])
            loser = "south" if accepted["id"] == north["id"] else "north"
            self.assertEqual(len(self.party(loser)["party"]["members"]), 1)
            refused = self.act("west", "apply_to_join", self.party(loser)["party"]["id"], status=409)
            self.assertEqual(refused, {"error": "already_in_party"})

    def test_concurrent_invitations_admit_a_character_to_only_one_group(self):
        with self.serve():
            for name in ACCOUNTS:
                self.enter(name)
            north, south = together(
                lambda: self.act("north", "invite", self.roles["west"])["party"],
                lambda: self.act("south", "invite", self.roles["west"])["party"],
            )
            invitations = {invite["party_id"]: invite["id"] for invite in self.party("west")["invitations"]}
            answers = together(
                *(
                    lambda group=group: request(
                        self.port,
                        "POST",
                        "/world/party",
                        self.tokens["west"],
                        {
                            "character_id": self.roles["west"],
                            "action": "accept",
                            "target": invitations[group["id"]],
                        },
                    )
                    for group in (north, south)
                )
            )
            self.assertEqual(sorted(status for status, _ in answers), [200, 409])
            membership = self.party("west")
            self.assertEqual(membership["invitations"], [])
            accepted = next(response["party"] for status, response in answers if status == 200)
            self.assertEqual(membership["party"], accepted)
            loser = "north" if accepted["leader_id"] == self.roles["south"] else "south"
            self.assertEqual(len(self.party(loser)["party"]["members"]), 1)

    def test_leader_cancels_only_its_invitation_and_retries_cannot_cancel_renewal(self):
        """Preserve another party's invite and reject stale cancellations after restart."""
        with self.serve():
            for name in ACCOUNTS:
                self.enter(name)
            north = self.act("north", "invite", self.roles["west"])["party"]
            south = self.act("south", "invite", self.roles["west"])["party"]
            pending = {invitation["party_id"]: invitation for invitation in self.party("west")["invitations"]}
            revoked, competing = pending[north["id"]], pending[south["id"]]

            self.assertEqual(
                self.act("south", "cancel_invite", revoked["id"], status=409), {"error": "invitation_not_pending"}
            )
            self.assertEqual(self.act("west", "cancel_invite", revoked["id"], status=409), {"error": "leader_required"})
            self.assertEqual(
                self.party("north")["outgoing_invitations"],
                [
                    {"id": revoked["id"], "invitee_id": self.roles["west"], "expires_at": revoked["expires_at"]},
                ],
            )
            response = self.act("north", "cancel_invite", revoked["id"])
            self.assertEqual((response["party"], response["outgoing_invitations"]), (north, []))
            self.assertEqual(self.party("west")["invitations"], [competing])

        with self.serve():
            for name in ACCOUNTS:
                self.enter(name)
            self.assertEqual(self.party("west")["invitations"], [competing])
            self.assertEqual(self.party("north")["outgoing_invitations"], [])

            (renewed,) = self.act("north", "invite", self.roles["west"])["outgoing_invitations"]
            self.assertNotEqual(renewed["id"], revoked["id"])
            self.assertEqual(
                self.act("north", "cancel_invite", revoked["id"], status=409), {"error": "invitation_not_pending"}
            )
            self.assertEqual(self.act("west", "accept", revoked["id"], status=409), {"error": "invitation_not_pending"})
            self.assertEqual(self.party("north")["outgoing_invitations"], [renewed])
            self.assertEqual(
                {invite["id"] for invite in self.party("west")["invitations"]}, {competing["id"], renewed["id"]}
            )
            joined = self.act("west", "accept", renewed["id"])
            self.assertEqual(joined["party"]["id"], north["id"])
            self.assertEqual(self.party("north")["outgoing_invitations"], [])
            self.assertEqual(self.party("south")["outgoing_invitations"], [])

    def test_cancellation_and_acceptance_settle_only_one_outcome(self):
        """Allow either the cancellation or the join to commit when they race."""
        with self.serve():
            self.enter("north")
            self.enter("west")
            party = self.act("north", "invite", self.roles["west"])["party"]
            (invitation,) = self.party("west")["invitations"]
            cancelled, accepted = together(
                lambda: request(
                    self.port,
                    "POST",
                    "/world/party",
                    self.tokens["north"],
                    {
                        "character_id": self.roles["north"],
                        "action": "cancel_invite",
                        "target": invitation["id"],
                    },
                ),
                lambda: request(
                    self.port,
                    "POST",
                    "/world/party",
                    self.tokens["west"],
                    {
                        "character_id": self.roles["west"],
                        "action": "accept",
                        "target": invitation["id"],
                    },
                ),
            )
            self.assertEqual(sorted([cancelled[0], accepted[0]]), [200, 409])
            rejected = accepted if cancelled[0] == 200 else cancelled
            self.assertEqual(rejected[1], {"error": "invitation_not_pending"})
            self.assertEqual(self.party("north")["outgoing_invitations"], [])
            recipient = self.party("west")
            self.assertEqual(recipient["invitations"], [])
            if cancelled[0] == 200:
                self.assertIsNone(recipient["party"])
                self.assertEqual(self.party("north")["party"], party)
            else:
                self.assertEqual(recipient["party"]["id"], party["id"])
                self.assertEqual(self.party("north")["party"], recipient["party"])

    def test_last_member_leaves_only_when_the_party_can_be_disbanded(self):
        """Preserve the last member and invitation if the party deletion is skipped.

        A normal retry after restart must remove the old party and its pending
        invitation together.
        """
        with self.serve():
            self.enter("north")
            self.enter("west")
            party_id = self.act("north", "invite", self.roles["west"])["party"]["id"]
            before = {player: self.party(player) for player in ("north", "west")}
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_party_disband BEFORE DELETE ON parties
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(self.leave("north", party_id, status=503), {"error": "storage_unavailable"})
            self.assertEqual({player: self.party(player) for player in before}, before)
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("DROP TRIGGER skip_party_disband")

        with self.serve():
            for player in before:
                self.enter(player)
                self.assertEqual(self.party(player), before[player])
            self.assertEqual(self.leave("north", party_id), {"party": None, "invitations": []})
            self.assertEqual(self.party("west"), {"party": None, "invitations": []})
            with closing(sqlite3.connect(self.database)) as database:
                self.assertIsNone(database.execute("SELECT id FROM parties WHERE id = ?", (party_id,)).fetchone())
            invited = self.act("north", "invite", self.roles["west"])
            self.assertNotEqual(invited["party"]["id"], party_id)

    def test_invalid_or_unowned_party_commands_leave_state_unchanged(self):
        with self.serve():
            self.enter("north")
            self.enter("west")
            for body in ({"action": []}, {"action": "invite"}, {"action": "invite", "target": True}):
                with self.subTest(body=body):
                    self.call(
                        "north", "POST", "/world/party", {"character_id": self.roles["north"], **body}, status=400
                    )
            self.act("north", "invite", self.roles["north"], status=409)
            self.act("north", "invite", 123456, status=404)
            self.call(
                "north",
                "POST",
                "/world/party",
                {
                    "character_id": self.roles["west"],
                    "action": "invite",
                    "target": self.roles["west"],
                },
                status=409,
            )
            self.assertEqual(self.party("north"), {"party": None, "invitations": []})
            self.assertEqual(self.party("west"), {"party": None, "invitations": []})

    def test_annex_survey_shares_progress_and_restores_individual_rewards(self):
        """Record one shared objective and settle each role's own reward once."""
        with self.serve():
            self.begin_annex_survey()
            self.command("west", "talk", "annex-surveyor")
            report = {"request_id": "annex-report"}
            leader = self.command("north", "talk", "annex-coordinator", **report)
            peer = self.world("west")
            for state in (leader, peer):
                self.assertEqual(state["quests"]["annex-survey"], {"status": "active", "progress": [1, 1]})
                self.assertEqual((state["xp"], state["coins"]), (0, 5))
                self.assertNotIn("annex-coordinator", [npc["id"] for npc in state["npcs"]])
            self.assertEqual(self.command("north", "talk", "annex-coordinator", **report), leader)
            self.assertEqual(self.world("west"), peer)

        with self.serve():
            for player, before in (("north", leader), ("west", peer)):
                self.assertEqual(self.enter(player)["campaign"], before)
            for player in ("north", "west"):
                self.command(player, "travel", "annex-exit")
                for z in range(4, -1, -1):
                    self.command(player, "move", [0, 0, z])
            claimed = self.command("north", "turn_in", "annex-survey", request_id="annex-reward")
            self.assertEqual((claimed["xp"], claimed["coins"]), (3, 7))
            self.assertEqual(self.command("north", "turn_in", "annex-survey", request_id="annex-reward"), claimed)
            peer = self.world("west")
            self.assertEqual((peer["xp"], peer["coins"]), (0, 5))
            claimed = self.command("west", "turn_in", "annex-survey", request_id="annex-reward")
            self.assertEqual((claimed["xp"], claimed["coins"]), (3, 7))
            self.assertEqual(self.command("west", "turn_in", "annex-survey", request_id="annex-reward"), claimed)
            self.assertEqual(self.command("west", "turn_in", "annex-survey", status=409), {"error": "quest_not_active"})
            self.assertEqual(self.world("west"), claimed)

    def test_annex_survey_does_not_advance_ineligible_group_members(self):
        """Keep earlier, absent, and distant roles on their own objectives."""
        for condition, progress in (("earlier", [0, 0]), ("left", [1, 0]), ("separate", [1, 0]), ("distant", [1, 0])):
            with self.subTest(condition=condition):
                self.database = self.database.with_name(f"party-{condition}.sqlite3")
                self.roles.clear()
                with self.serve():
                    party_id, instance_id = self.begin_annex_survey()
                    self.assertIn("annex-coordinator", [npc["id"] for npc in self.world("north")["npcs"]])
                    earlier = self.world("west")
                    self.assertNotIn("annex-coordinator", [npc["id"] for npc in earlier["npcs"]])
                    self.assertEqual(
                        self.command("west", "talk", "annex-coordinator", status=404), {"error": "npc_not_found"}
                    )
                    self.assertEqual(self.world("west"), earlier)
                    if condition != "earlier":
                        self.command("west", "talk", "annex-surveyor")
                    if condition == "left":
                        self.leave("west", party_id)
                    elif condition == "separate":
                        self.command("west", "travel", "annex-exit")
                        solo = self.command("west", "travel", "annex-gate")["instance"]
                        self.assertNotEqual(solo["id"], instance_id)
                    elif condition == "distant":
                        self.command("west", "move", [1, 0, 0])
                    self.command("north", "talk", "annex-coordinator")
                    self.assertEqual(self.world("west")["quests"]["annex-survey"]["progress"], progress)
                    if condition == "left":
                        self.assertEqual(self.join_party("north", "west"), party_id)
                        rejoined = self.command("west", "party_travel", "annex-gate")
                        self.assertEqual(rejoined["instance"]["id"], instance_id)
                        self.assertEqual(rejoined["quests"]["annex-survey"]["progress"], progress)
                with self.serve():
                    for player, expected in (("north", [1, 1]), ("west", progress)):
                        restored = self.enter(player)["campaign"]
                        self.assertEqual(restored["quests"]["annex-survey"]["progress"], expected)

    def test_annex_survey_projects_only_the_current_shared_objective(self):
        """Show the actionable report to each eligible role across membership changes."""
        quest = "annex-survey"
        objectives = [
            {
                "quest": quest,
                "action": "talk",
                "target": "annex-coordinator",
                "position": [0, 0, 2],
            }
        ]
        with self.serve():
            party_id, instance_id = self.begin_annex_survey()
            north, west = self.world("north"), self.world("west")
            self.assertEqual(north["quests"][quest]["progress"], [1, 0])
            self.assertEqual(west["quests"][quest]["progress"], [0, 0])
            self.assertEqual(north.get("shared_objectives"), objectives)
            self.assertNotIn("shared_objectives", west)

            advanced = self.command("west", "talk", "annex-surveyor")
            self.assertEqual(advanced.get("shared_objectives"), objectives)
            self.leave("west", party_id)
            left = self.world("west")
            self.assertIsNone(left["instance"])
            self.assertNotIn("shared_objectives", left)
            self.assertEqual(left["quests"][quest]["progress"], [1, 0])
            self.assertEqual(self.world("north").get("shared_objectives"), objectives)

            self.assertEqual(self.join_party("north", "west"), party_id)
            self.assertNotIn("shared_objectives", self.world("west"))
            rejoined = self.command("west", "party_travel", "annex-gate")
            self.assertEqual(rejoined["instance"]["id"], instance_id)
            self.assertEqual(rejoined.get("shared_objectives"), objectives)

        with self.serve():
            for player in ("north", "west"):
                restored = self.enter(player)["campaign"]
                self.assertEqual(restored["instance"]["id"], instance_id)
                self.assertEqual(restored.get("shared_objectives"), objectives)
            (objective,) = objectives
            report = self.command("west", objective["action"], objective["target"])
            for state in (report, self.world("north")):
                self.assertEqual(state["quests"][quest]["progress"], [1, 1])
                self.assertNotIn("shared_objectives", state)

    def test_scheduled_quest_restores_claimed_and_expired_roles_at_the_boundary(self):
        """Close a timed quest at the saved deadline and reopen it next day."""
        day = 86_400
        opening = 20_000 * day + 33_000
        closing = opening + 420
        quest = "station-log"
        self.now = opening - 1
        with self.serve():
            for player in ("north", "west"):
                self.enter(player)
                self.command(player, "talk", "lab-guide")
                self.assertEqual(self.command(player, "accept", quest, status=409), {"error": "quest_window_closed"})
            old_move = self.command("north", "move", [1, 0, 0], request_id="move-before-window")
            self.now = opening
            for player in ("north", "west"):
                accepted = self.command(player, "accept", quest)
                self.assertEqual(
                    accepted["quests"][quest],
                    {
                        "status": "active",
                        "progress": [0],
                        "deadline": closing,
                        "remaining": 420,
                    },
                )
                self.assertEqual(self.command(player, "accept", quest, status=409), {"error": "quest_already_taken"})
                self.command(player, "talk", "lab-guide")
            self.now = closing - 1
            for player in ("north", "west"):
                self.assertEqual(self.world(player)["quests"][quest]["remaining"], 1)
            claimed = self.command("north", "turn_in", quest, request_id="station-reward")
            self.assertEqual((claimed["xp"], claimed["coins"]), (4, 6))
            self.assertEqual(self.command("north", "accept", quest, status=409), {"error": "quest_already_taken"})
            self.assertEqual(self.command("north", "turn_in", quest, status=409), {"error": "quest_not_active"})

        self.now = closing
        with self.serve():
            self.assertEqual(self.enter("north")["campaign"], claimed)
            expired = self.enter("west")["campaign"]
            self.assertEqual(
                expired["quests"][quest],
                {
                    "status": "expired",
                    "progress": [1],
                    "deadline": closing,
                    "remaining": 0,
                },
            )
            self.assertEqual((expired["xp"], expired["coins"]), (0, 5))
            self.assertEqual(self.command("west", "turn_in", quest, status=409), {"error": "quest_not_active"})
            self.assertEqual(self.command("west", "accept", quest, status=409), {"error": "quest_window_closed"})
            self.assertEqual(self.world("west"), expired)
            self.assertEqual(self.command("north", "turn_in", quest, request_id="station-reward"), claimed)
            self.assertEqual(self.command("north", "move", [1, 0, 0], request_id="move-before-window"), old_move)
            self.assertEqual(self.world("north"), claimed)
            self.now = opening + day
            for player in ("north", "west"):
                reopened = self.command(player, "accept", quest)
                self.assertEqual(
                    reopened["quests"][quest],
                    {
                        "status": "active",
                        "progress": [0],
                        "deadline": closing + day,
                        "remaining": 420,
                    },
                )
                self.assertEqual(self.command(player, "accept", quest, status=409), {"error": "quest_already_taken"})
            self.command("north", "talk", "lab-guide")
            next_reward = self.command("north", "turn_in", quest, request_id="station-reward-next-day")
            self.assertEqual((next_reward["xp"], next_reward["coins"]), (8, 7))

    def test_two_parties_keep_independent_runs_and_return_to_their_own_positions(self):
        """Restore an active run but leave a cleared one after a server restart."""
        accounts = ACCOUNTS | {"east": "fourth-local-test-account-party-east"}
        with self.serve(accounts=accounts):
            self.reach_annex("north", "west", "south", "east")
            self.command("west", "move", [0, 0, 5])
            runs = []
            for leader, peer in (("north", "west"), ("south", "east")):
                self.join_party(leader, peer)
                run = self.command(leader, "party_travel", "annex-gate")["instance"]
                runs.append(run["id"])
                self.assertEqual(self.command(peer, "party_travel", "annex-gate")["instance"]["id"], run["id"])
            self.assertNotEqual(*runs)
            targets = self.world("south")["monsters"]
            self.command("east", "move", [1, 0, 0])
            self.call("west", "DELETE", "/session")
            self.command("north", "move", [1, 0, 0])
            cleared = self.command("north", "use_skill", "annex-guard", skill="strike")
            self.assertEqual(cleared["instance"]["status"], "cleared")
            self.assertEqual(self.world("north")["instance"]["status"], "cleared")

        with self.serve(accounts=accounts):
            for player, z in (("west", 5), ("north", 4)):
                with self.subTest(player=player):
                    returned = self.enter(player)["campaign"]
                    self.assertIsNone(returned["instance"])
                    self.assertEqual((returned["scene"], returned["position"]), ("lab-entry", [0, 0, z]))
                    self.assertEqual(returned["last_instance"], {"id": runs[0], "status": "cleared"})
                    self.assertEqual(self.world(player)["position"], returned["position"])
            for player, x in (("south", 0), ("east", 1)):
                active = self.enter(player)["campaign"]
                self.assertEqual((active["scene"], active["position"]), ("lab-annex", [x, 0, 0]))
                self.assertEqual(active["instance"]["id"], runs[1])
                self.assertEqual(active["instance"]["status"], "active")
                self.assertEqual(active["monsters"], targets)
                self.assertEqual(active["xp"], 0)

    def test_party_shares_dungeon_outcome_and_has_independent_return_points_after_restart(self):
        with self.serve():
            self.reach_annex("north", "west", "south")
            party_id = self.join_party("north", "west")
            for player, error in (("west", "leader_required"), ("south", "party_required")):
                self.assertEqual(
                    self.command(player, "party_travel", "annex-gate", status=409)["error"],
                    error,
                )
            north = self.command("north", "party_travel", "annex-gate")
            west = self.command("west", "party_travel", "annex-gate")
            south = self.command("south", "travel", "annex-gate")
            shared_id = north["instance"]["id"]
            self.assertEqual(west["instance"]["id"], shared_id)
            self.assertEqual(north["instance"]["deadline"], west["instance"]["deadline"])
            self.assertNotEqual(south["instance"]["id"], shared_id)

        with self.serve():
            for player in ACCOUNTS:
                self.assertEqual(self.enter(player)["campaign"]["scene"], "lab-annex")
            self.assertEqual(self.world("north")["instance"]["id"], shared_id)
            self.assertEqual(self.world("west")["instance"]["id"], shared_id)
            self.command("north", "move", [1, 0, 0])
            before = self.command("west", "move", [1, 0, 0])
            victory = self.command("north", "use_skill", "annex-guard", skill="strike")
            self.assertEqual(victory["instance"]["status"], "cleared")
            self.assertEqual(victory["xp"], 1)
            denied = self.command(
                "west",
                "use_skill",
                "annex-guard",
                skill="strike",
                state_version=before["state_version"],
                status=409,
            )
            self.assertEqual(denied["error"], "stale_world_state")
            peer = self.world("west")
            self.assertEqual(peer["instance"]["status"], "cleared")
            self.assertEqual(peer["monsters"], [])
            self.assertEqual(peer["xp"], 0)
            self.assertEqual(len(self.world("south")["monsters"]), 1)

            self.leave("north", party_id)
            leaving = self.world("north")
            self.assertEqual((leaving["scene"], leaving["position"]), ("lab-entry", [0, 0, 4]))
            self.assertEqual(leaving["last_instance"], {"id": shared_id, "status": "cleared"})
            self.assertEqual(self.world("west")["instance"]["id"], shared_id)
            self.assertEqual(self.party("west")["party"]["leader_id"], self.roles["west"])
            returned = self.command("west", "travel", "annex-exit")
            self.assertEqual((returned["scene"], returned["position"]), ("lab-entry", [0, 0, 4]))
            self.assertEqual(returned["last_instance"], leaving["last_instance"])

    def test_shared_instance_only_exposes_summoned_companions_of_current_members(self):
        """Restore peer visibility after role entry and hide revoked companions immediately."""
        companion = "field-scout"
        with self.serve():
            self.reach_annex("north", "west", "south")
            party_id = self.act("north", "invite", self.roles["west"])["party"]["id"]
            self.act("south", "invite", self.roles["west"])
            invitation = next(invite for invite in self.party("west")["invitations"] if invite["party_id"] == party_id)
            self.act("west", "accept", invitation["id"])
            first = self.command("north", "party_travel", "annex-gate")["instance"]
            self.assertEqual(self.command("west", "party_travel", "annex-gate")["instance"]["id"], first["id"])
            other = self.command("south", "party_travel", "annex-gate")["instance"]
            self.assertNotEqual(other["id"], first["id"])
            self.command("north", "claim_companion", companion)
            self.assertNotIn("party_companions", self.world("west"))
            self.command("north", "summon_companion", companion)
            visible = [{"owner_id": self.roles["north"], "companion_id": companion, "active": True}]
            self.assertEqual(self.world("west").get("party_companions"), visible)
            self.assertNotIn("party_companions", self.world("north"))
            self.assertNotIn("party_companions", self.world("south"))
            self.command("north", "dismiss_companion", companion)
            self.assertNotIn("party_companions", self.world("west"))
            self.command("north", "summon_companion", companion)

        with self.serve():
            self.enter("west")
            self.assertNotIn("party_companions", self.world("west"))
            self.enter("north")
            self.assertEqual(self.world("west")["party_companions"], visible)
            self.command("west", "claim_companion", companion)
            self.command("west", "summon_companion", companion)
            self.assertEqual(
                self.world("north")["party_companions"],
                [
                    {"owner_id": self.roles["west"], "companion_id": companion, "active": True},
                ],
            )
            self.leave("north", party_id)
            self.assertNotIn("party_companions", self.world("west"))
            self.assertNotIn("party_companions", self.world("north"))

    def test_scene_restriction_dismisses_an_owned_companion_without_losing_its_rank(self):
        """Keep the old save and hide its active companion read under a restricted scene."""
        scout = "field-scout"
        with self.serve():
            self.begin_annex_survey()
            self.command("north", "claim_companion", scout)
            self.command("north", "summon_companion", scout)
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute(
                    """
                    UPDATE campaign_state SET state = json_set(state, '$.companion_rank', 2)
                    WHERE character_id = ?
                """,
                    (self.roles["north"],),
                )
            self.assertEqual(self.world("north")["companion_progress"], {"rank": 2, "gather_reach": 2})
            visible = self.world("west")["party_companions"]

        restricted = CONTENT["scenes"]["lab-annex"]
        with patch.dict(restricted, allow_companion=False), self.serve():
            self.enter("west")
            restored = self.enter("north")["campaign"]
            self.assertTrue(restored["companion"]["owned"])
            self.assertFalse(restored["companion"]["active"])
            self.assertEqual(restored["companion_progress"], {"rank": 2, "gather_reach": 1})
            self.assertNotIn("party_companions", self.world("west"))
            self.assertEqual(
                self.command("north", "summon_companion", scout, status=409), {"error": "companion_scene_unavailable"}
            )
            self.command("north", "travel", "annex-exit")
            active = self.command("north", "summon_companion", scout)
            self.assertEqual(active["companion_progress"], {"rank": 2, "gather_reach": 2})
            arrived = self.command("north", "party_travel", "annex-gate")
            self.assertFalse(arrived["companion"]["active"])
            self.assertEqual(arrived["companion_progress"], {"rank": 2, "gather_reach": 1})

        with self.serve():
            self.enter("west")
            self.assertFalse(self.enter("north")["campaign"]["companion"]["active"])
            self.assertNotIn("party_companions", self.world("west"))
            resumed = self.command("north", "summon_companion", scout)
            self.assertEqual(resumed["companion_progress"], {"rank": 2, "gather_reach": 2})
            self.assertEqual(self.world("west")["party_companions"], visible)

    def test_companion_visibility_cannot_pair_old_membership_with_new_presence(self):
        """Hide a companion whose owner enters only after the viewer leaves."""
        with self.serve():
            self.reach_annex("north", "west")
            party = self.act("north", "invite", self.roles["west"])["party"]["id"]
            invitation = self.party("west")["invitations"][0]["id"]
            self.act("west", "accept", invitation)
            for player in ("north", "west"):
                self.command(player, "party_travel", "annex-gate")
            self.command("north", "claim_companion", "field-scout")
            self.command("north", "summon_companion", "field-scout")

        with self.serve():
            self.enter("west")

            def leave_then_join():
                self.leave("west", party)
                self.enter("north")

            self.assertNotIn("party_companions", self.read_during_presence_change(leave_then_join))
            self.assertNotIn("party_companions", self.world("west"))

    def test_companion_visibility_cannot_pair_new_membership_with_old_presence(self):
        """Hide a companion whose owner signs out before the viewer joins."""
        with self.serve():
            self.reach_annex("north", "west")
            self.act("north", "invite", self.roles["west"])
            invitation = self.party("west")["invitations"][0]["id"]
            self.command("north", "party_travel", "annex-gate")
            self.command("north", "claim_companion", "field-scout")
            self.command("north", "summon_companion", "field-scout")

            def sign_out_then_join():
                self.call("north", "DELETE", "/session")
                self.act("west", "accept", invitation)
                self.command("west", "party_travel", "annex-gate")

            self.assertNotIn(
                "party_companions",
                self.read_during_presence_change(
                    sign_out_then_join,
                    change_after_sample=True,
                ),
            )
            self.assertNotIn("party_companions", self.world("west"))

    def read_during_presence_change(self, transition, *, change_after_sample=False):
        """Run HTTP writes at the presence read boundary when it is reached."""
        check_started = Future()
        changed = Event()
        online_role_ids = LocalWorldServer.online_role_ids

        def wait_for_transition(server):
            online = online_role_ids(server) if change_after_sample else None
            check_started.set_result(None)
            changed.wait(timeout=1)
            return online if change_after_sample else online_role_ids(server)

        def apply_transition():
            try:
                transition()
            finally:
                changed.set()

        with patch.object(LocalWorldServer, "online_role_ids", wait_for_transition), ThreadPoolExecutor(2) as workers:
            reading = workers.submit(self.world, "west")
            completed, _ = wait((reading, check_started), timeout=5, return_when=FIRST_COMPLETED)
            self.assertTrue(completed, "world read did not reach a presence decision")
            writing = workers.submit(apply_transition)
            result = reading.result(timeout=5)
            writing.result(timeout=5)
        return result

    def test_shared_combat_drop_is_claimed_once_and_survives_restart(self):
        """Create one visible drop and serialize two competing pickups."""
        approach = ([1, 0, 0], [2, 0, 0], [3, 0, 0], [3, 0, 1])
        with self.serve():
            self.reach_annex("north", "west", "south")
            party_id = self.act("north", "invite", self.roles["west"])["party"]["id"]
            self.act("south", "invite", self.roles["west"])
            invitation = next(invite for invite in self.party("west")["invitations"] if invite["party_id"] == party_id)
            self.act("west", "accept", invitation["id"])
            shared = self.command("north", "party_travel", "annex-gate")["instance"]
            self.command("west", "party_travel", "annex-gate")
            other = self.command("south", "party_travel", "annex-gate")["instance"]
            self.assertNotEqual(shared["id"], other["id"])
            before = {name: self.world(name)["items"] for name in ACCOUNTS}
            starting_xp = self.world("north")["xp"]
            for step in approach:
                self.command("north", "move", step)
            hit = self.command("north", "use_skill", "annex-scout", skill="strike")
            self.assertNotIn("party_loot", hit)
            victory = self.command("north", "use_skill", "annex-scout", skill="strike", request_id="scout-victory")
            (drop,) = victory["party_loot"]
            self.assertEqual((drop["item"], drop["position"]), ("fiber", [3, 0, 2]))
            self.assertEqual((victory["xp"], victory["items"]), (starting_xp + 1, before["north"]))
            self.assertEqual(self.world("west")["party_loot"], [drop])
            for step in approach:
                self.command("south", "move", step)
            self.assertNotIn("party_loot", self.world("south"))
            denied = self.command("south", "pick_party_loot", drop["id"], status=404)
            self.assertEqual(denied, {"error": "party_loot_not_found"})
            denied = self.command("west", "pick_party_loot", drop["id"], status=409)
            self.assertEqual(denied, {"error": "party_loot_out_of_range"})
            self.assertEqual(self.world("west")["party_loot"], [drop])
            self.assertEqual(
                self.command("north", "use_skill", "annex-scout", skill="strike", request_id="scout-victory"), victory
            )
            self.assertEqual(self.world("west")["party_loot"], [drop])

        with self.serve():
            for name in ACCOUNTS:
                self.enter(name)
            self.assertEqual(self.world("west")["party_loot"], [drop])
            for step in approach:
                self.command("west", "move", step)
            players = ("north", "west")
            bodies = {
                name: {
                    "character_id": self.roles[name],
                    "action": "pick_party_loot",
                    "target": drop["id"],
                    "request_id": "shared-drop",
                }
                for name in players
            }
            outcomes = together(
                *(
                    lambda player=name: request(self.port, "POST", "/world/action", self.tokens[player], bodies[player])
                    for name in players
                )
            )
            self.assertEqual(sorted(status for status, _ in outcomes), [200, 404])
            winner, receipt = next((name, result) for name, (status, result) in zip(players, outcomes) if status == 200)
            expected = before[winner] | {"fiber": before[winner].get("fiber", 0) + 1}
            self.assertEqual(receipt["campaign"]["items"], expected)

        with self.serve():
            for name in ACCOUNTS:
                self.enter(name)
                restored = self.world(name)
                self.assertEqual(restored["items"], expected if name == winner else before[name])
                self.assertNotIn("party_loot", restored)
            self.assertEqual(self.call(winner, "POST", "/world/action", bodies[winner]), receipt)
            self.command(winner, "pick_party_loot", drop["id"], status=404)
            self.assertEqual(self.world(winner)["items"], expected)

    def test_late_member_sees_shared_target_respawn_at_the_same_deadline_after_restart(self):
        """Restore one shared target without awarding anything before the next defeat."""
        scout = {"id": "annex-scout", "position": [3, 0, 2], "health": 6}
        steps = ([1, 0, 0], [2, 0, 0], [3, 0, 0], [3, 0, 1])
        with self.serve():
            self.reach_annex("north", "west", "south")
            self.act("north", "invite", self.roles["west"])
            opened = self.command("north", "party_travel", "annex-gate")
            instance_id = opened["instance"]["id"]
            self.assertIn(scout, opened["monsters"])
            solo = self.command("south", "travel", "annex-gate")
            self.assertNotIn(scout["id"], {monster["id"] for monster in solo["monsters"]})
            for step in steps:
                self.command("north", "move", step)
            self.command("north", "use_skill", scout["id"], skill="strike")
            defeated = self.command("north", "use_skill", scout["id"], skill="strike", request_id="scout-first")
            self.assertNotIn(scout["id"], {monster["id"] for monster in defeated["monsters"]})
            self.assertEqual((defeated["instance"]["status"], defeated["xp"]), ("active", 1))

            self.now += 3
            invitation = self.party("west")["invitations"][0]
            self.act("west", "accept", invitation["id"])
            late = self.command("west", "party_travel", "annex-gate")
            self.assertEqual(late["instance"]["id"], instance_id)
            self.assertNotIn(scout["id"], {monster["id"] for monster in late["monsters"]})
            self.assertEqual(late["xp"], 0)
            for step in steps:
                self.command("west", "move", step)
            before = {player: self.world(player) for player in ("north", "west")}

        with self.serve():
            self.now += 4
            for player in before:
                waiting = self.enter(player)["campaign"]
                self.assertEqual(waiting["instance"]["id"], instance_id)
                self.assertEqual(waiting["monsters"], before[player]["monsters"])
            self.assertEqual(
                self.command("west", "use_skill", scout["id"], skill="strike", status=404),
                {"error": "monster_not_found"},
            )
            self.now += 1
            north, west = together(lambda: self.world("north"), lambda: self.world("west"))
            self.assertEqual(north["monsters"], west["monsters"])
            for player, restored in (("north", north), ("west", west)):
                self.assertIn(scout, restored["monsters"])
                self.assertEqual(restored["state_version"], before[player]["state_version"] + 1)
                for field in ("xp", "items", "quests"):
                    self.assertEqual(restored[field], before[player][field])
            self.assertEqual(
                self.command("north", "use_skill", scout["id"], skill="strike", request_id="scout-first"), defeated
            )
            self.assertEqual(self.enter("south")["campaign"]["monsters"], solo["monsters"])

            self.command("west", "skill_assign", {"slot": 1, "skill": "strike"})
            attack = {"slot": 1, "monster": scout["id"]}
            damaged = self.command("west", "skill_use", attack)
            self.assertIn({**scout, "health": 3}, damaged["monsters"])
            self.assertEqual(self.world("north")["monsters"], damaged["monsters"])
            second = self.command("west", "skill_use", attack)
            self.assertEqual((second["instance"]["status"], second["xp"]), ("active", 1))
            self.now += 8
            self.assertIn(scout, self.world("north")["monsters"])
            self.assertEqual(self.world("west")["xp"], 1)

            self.command("west", "move", [3, 0, 0])
            won = self.command("west", "use_skill", "annex-guard", skill="strike")
            self.assertEqual(won["instance"]["status"], "cleared")
            self.assertEqual(self.world("north")["monsters"], [])

    def test_shared_respawn_does_not_extend_an_expiring_instance(self):
        """Return both roles when the instance and its respawn reach their deadline together."""
        with self.serve():
            self.reach_annex("north", "west")
            self.join_party("north", "west")
            first = self.command("north", "party_travel", "annex-gate")["instance"]
            self.command("west", "party_travel", "annex-gate")
            self.now = first["deadline"] - 8
            for step in ([1, 0, 0], [2, 0, 0], [3, 0, 0], [3, 0, 1]):
                self.command("north", "move", step)
            for _ in range(2):
                self.command("north", "use_skill", "annex-scout", skill="strike")

            self.now = first["deadline"]
            for player in ("north", "west"):
                returned = self.world(player)
                self.assertEqual(returned["scene"], "lab-entry")
                self.assertIsNone(returned["instance"])
                self.assertEqual(returned["last_instance"], {"id": first["id"], "status": "timeout"})
                with closing(sqlite3.connect(self.database)) as database:
                    saved_status = database.execute(
                        "SELECT status FROM party_instances WHERE id = ?", (first["id"],)
                    ).fetchone()
                self.assertEqual(saved_status, ("timeout",))
            fresh = self.command("north", "party_travel", "annex-gate")
            self.assertNotEqual(fresh["instance"]["id"], first["id"])
            self.assertIn({"id": "annex-scout", "position": [3, 0, 2], "health": 6}, fresh["monsters"])

    def test_existing_shared_instance_keeps_its_saved_targets(self):
        """Keep the old flat combat snapshot playable after a catalogue update."""
        with self.serve():
            self.reach_annex("north", "west")
            self.join_party("north", "west")
            old = self.command("north", "party_travel", "annex-gate")["instance"]
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute(
                    "UPDATE party_instances SET monsters = ? WHERE id = ?", ('{"annex-guard": 3}', old["id"])
                )

        with self.serve():
            self.enter("west")
            joined = self.command("west", "party_travel", "annex-gate")
            self.assertEqual(joined["instance"]["id"], old["id"])
            self.assertEqual([monster["id"] for monster in joined["monsters"]], ["annex-guard"])
            self.command("west", "move", [1, 0, 0])
            won = self.command("west", "use_skill", "annex-guard", skill="strike")
            self.assertEqual(won["instance"]["status"], "cleared")

    def test_party_travel_rolls_back_if_the_shared_instance_write_is_skipped(self):
        """Keep both roles at the entrance until their common instance is saved.

        Retry the same request after restart and restore its resulting instance
        when both roles reconnect again.
        """
        with self.serve():
            self.reach_annex("north", "west")
            party_id = self.join_party("north", "west")
            before = {player: self.world(player) for player in ("north", "west")}
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_shared_instance BEFORE INSERT ON party_instances
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(
                self.command("north", "party_travel", "annex-gate", request_id="open-annex", status=503),
                {"error": "storage_unavailable"},
            )
            self.assertEqual({player: self.world(player) for player in before}, before)
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("DROP TRIGGER skip_shared_instance")

        with self.serve():
            for player in before:
                self.assertEqual(self.enter(player)["campaign"], before[player])
            opened = self.command("north", "party_travel", "annex-gate", request_id="open-annex")
            self.assertEqual(self.command("north", "party_travel", "annex-gate", request_id="open-annex"), opened)
            joined = self.command("west", "party_travel", "annex-gate")
            self.assertEqual(joined["instance"], opened["instance"])
            with closing(sqlite3.connect(self.database)) as database:
                rows = database.execute("SELECT id FROM party_instances WHERE party_id = ?", (party_id,)).fetchall()
                self.assertEqual(rows, [(opened["instance"]["id"],)])

        with self.serve():
            for player in before:
                self.assertEqual(self.enter(player)["campaign"]["instance"], opened["instance"])

    def test_returning_member_must_enter_the_replacement_instance_after_timeout(self):
        """Require a fresh admission after a matched party's leader opens a replacement."""
        route = "/world/matchmaking"
        join = {"action": "join", "require_ready": True, "destination": "lab-annex"}
        with self.serve():
            self.reach_annex("north", "west", "south")
            self.assertEqual(self.call("west", "POST", route, join)["status"], "waiting")
            proposal = self.call("north", "POST", route, join)
            ready = {"action": "ready", "proposal_id": proposal["proposal_id"]}
            self.call("west", "POST", route, ready)
            grouped = self.call("north", "POST", route, ready)["party"]
            self.assertEqual(grouped["leader_id"], self.roles["west"])
            opened = self.command("west", "party_travel", "annex-gate", request_id="old-annex")
            self.assertEqual(self.command("west", "party_travel", "annex-gate", request_id="old-annex"), opened)
            self.assertEqual(self.world("west"), opened)
            old = opened["instance"]
            self.assertEqual(self.command("north", "party_travel", "annex-gate")["instance"], old)
            self.act(
                "west", "transfer_leadership", self.roles["north"], membership_id=self.party("west")["membership_id"]
            )
            private = self.command("south", "travel", "annex-gate")["instance"]
            self.assertNotEqual(private["id"], old["id"])
            self.call("west", "DELETE", "/session")
            self.now = old["deadline"]
            self.assertIsNone(self.world("north")["instance"])
            new = self.command("north", "party_travel", "annex-gate")["instance"]
            self.assertNotEqual(old["id"], new["id"])

        with self.serve():
            self.assertEqual(self.enter("north")["campaign"]["instance"], new)
            for name, previous in (("west", old), ("south", private)):
                returned = self.enter(name)["campaign"]
                self.assertIsNone(returned["instance"])
                self.assertEqual(returned["last_instance"], {"id": previous["id"], "status": "timeout"})
                self.assertEqual(returned["position"], [0, 0, 4])
            self.assertEqual(
                self.command("west", "party_travel", "annex-gate", request_id="old-annex", status=409),
                {"error": "stale_party_instance_entry"},
            )
            self.assertIsNone(self.world("west")["instance"])
            admitted = self.command("west", "party_travel", "annex-gate", request_id="new-annex")
            self.assertEqual(admitted["instance"], new)
            self.assertEqual(self.command("west", "party_travel", "annex-gate", request_id="new-annex"), admitted)
            self.assertEqual(
                self.command("west", "party_travel", "annex-gate", request_id="old-annex", status=409),
                {"error": "stale_party_instance_entry"},
            )
            self.assertEqual(self.world("west"), admitted)
            self.assertEqual(self.world("north")["instance"], new)

    def test_party_timeout_moves_each_role_back_without_reusing_the_instance(self):
        with self.serve():
            self.reach_annex("north", "west")
            self.join_party("north", "west")
            instance = self.command("north", "party_travel", "annex-gate")["instance"]
            self.command("west", "party_travel", "annex-gate")
            self.command("north", "move", [1, 0, 0])
            self.now = instance["deadline"]
            last_hit = self.command("north", "use_skill", "annex-guard", skill="strike")
            self.assertEqual(last_hit["xp"], 0)
            for player in ("north", "west"):
                returned = self.world(player)
                self.assertIsNone(returned["instance"])
                self.assertEqual(returned["last_instance"], {"id": instance["id"], "status": "timeout"})
                self.assertEqual(returned["position"], [0, 0, 4])
            next_instance = self.command("north", "party_travel", "annex-gate")["instance"]
            self.assertNotEqual(instance["id"], next_instance["id"])
            self.assertEqual(self.command("west", "party_travel", "annex-gate")["instance"]["id"], next_instance["id"])

    def test_concurrent_final_hits_award_one_kill(self):
        with self.serve():
            self.reach_annex("north", "west")
            self.join_party("north", "west")
            bodies = {}
            for player in ("north", "west"):
                self.command(player, "party_travel", "annex-gate")
                moved = self.command(player, "move", [1, 0, 0])
                bodies[player] = {
                    "character_id": self.roles[player],
                    "action": "use_skill",
                    "target": "annex-guard",
                    "skill": "strike",
                    "request_id": "final-hit",
                    "state_version": moved["state_version"],
                }
            outcomes = together(
                *(
                    lambda player=player: request(
                        self.port, "POST", "/world/action", self.tokens[player], bodies[player]
                    )
                    for player in ("north", "west")
                )
            )
            self.assertEqual(sorted(status for status, _ in outcomes), [200, 409])
            self.assertIn((409, {"error": "stale_world_state"}), outcomes)
            north, west = [self.world(player) for player in ("north", "west")]
            self.assertEqual(north["last_instance"], west["last_instance"])
            self.assertEqual(north["last_instance"]["status"], "cleared")
            self.assertEqual(north["xp"] + west["xp"], 1)

    def test_replayed_leave_cannot_remove_a_character_who_rejoined_the_same_party(self):
        with self.serve():
            self.reach_annex("north", "west")
            party_id = self.join_party("north", "west")
            first = self.command("north", "party_travel", "annex-gate")["instance"]
            self.command("west", "party_travel", "annex-gate")
            membership = self.party("west")["membership_id"]
            request_body = {
                "character_id": self.roles["west"],
                "action": "leave",
                "target": party_id,
                "membership_id": membership,
            }
            self.call("west", "POST", "/world/party", request_body)
            self.now = first["deadline"]
            self.world("north")
            self.assertEqual(self.join_party("north", "west"), party_id)
            self.assertNotEqual(self.party("west")["membership_id"], membership)
            self.command("north", "party_travel", "annex-gate")
            newer = self.command("west", "party_travel", "annex-gate")["instance"]
            self.assertNotEqual(first["id"], newer["id"])
            self.call("west", "POST", "/world/party", request_body, status=409)
            self.assertEqual(self.world("west")["instance"]["id"], newer["id"])

    def test_leadership_revision_upgrade_preserves_membership_and_admissions(self):
        """Keep legacy snapshots intact when adding the internal leadership revision."""
        with self.serve():
            for player in ACCOUNTS:
                self.enter(player)
            party_id = self.join_party("north", "west")
            self.act("north", "invite", self.roles["south"])
            self.act("south", "apply_to_join", party_id)
            before = {player: self.party(player) for player in ACCOUNTS}

        with closing(sqlite3.connect(self.database)) as database, database:
            database.execute("ALTER TABLE parties DROP COLUMN leadership_revision")

        with self.serve():
            for player in ACCOUNTS:
                self.enter(player)
                self.assertEqual(self.party(player), before[player])
            transferred = self.act(
                "north", "transfer_leadership", self.roles["west"], membership_id=before["north"]["membership_id"]
            )
            self.assertEqual(transferred["party"], {**before["north"]["party"], "leader_id": self.roles["west"]})
            self.assertEqual(transferred["membership_id"], before["north"]["membership_id"])
            self.assertEqual(self.party("west")["membership_id"], before["west"]["membership_id"])
            self.assertEqual(self.party("west")["join_requests"], before["north"]["join_requests"])
            self.assertEqual(self.party("south")["invitations"], [])

    def test_existing_party_members_are_assigned_membership_ids_on_upgrade(self):
        with self.serve():
            self.enter("north")
            self.enter("west")
            party_id = self.join_party("north", "west")
        with closing(sqlite3.connect(self.database)) as database, database:
            database.execute("DROP INDEX memberships_by_id")
            database.execute("ALTER TABLE party_members DROP COLUMN membership_id")
        with self.serve():
            self.enter("north")
            self.enter("west")
            north = self.party("north")
            west = self.party("west")
            self.assertEqual(north["party"], west["party"])
            self.assertNotEqual(north["membership_id"], west["membership_id"])
            self.assertIsNone(self.leave("west", party_id)["party"])
            self.assertEqual(self.party("north")["party"]["id"], party_id)

    def test_defeated_player_leaves_a_closed_party_run_on_reentry(self):
        """Preserve the defeat and the other player's result when the room closes offline."""
        with self.serve():
            self.reach_annex("north", "west")
            self.join_party("north", "west")
            run = self.command("north", "party_travel", "annex-gate")["instance"]
            self.command("west", "party_travel", "annex-gate")
            start = self.command("north", "move", [1, 0, 0])
            for _ in range(start["health"]):
                self.command("north", "wait", None)
            self.assertEqual(self.enter("north")["campaign"]["instance"]["status"], "defeated")
            self.call("north", "DELETE", "/session")
            self.command("west", "move", [1, 0, 0])
            victory = self.command("west", "use_skill", "annex-guard", skill="strike")
            self.assertEqual(victory["instance"]["status"], "cleared")

        with self.serve():
            returned = self.enter("north")["campaign"]
            self.assertIsNone(returned["instance"])
            self.assertEqual(returned["last_instance"], {"id": run["id"], "status": "defeated"})
            self.assertEqual((returned["health"], returned["xp"]), (0, start["xp"]))
            self.assertEqual((returned["scene"], returned["position"]), ("lab-entry", [0, 0, 4]))

    def test_defeated_member_can_respawn_without_ending_the_shared_dungeon(self):
        with self.serve():
            self.reach_annex("north", "west")
            self.join_party("north", "west")
            shared_id = self.command("north", "party_travel", "annex-gate")["instance"]["id"]
            self.command("west", "party_travel", "annex-gate")
            start = self.command("north", "move", [1, 0, 0])
            for _ in range(start["health"]):
                defeated = self.command("north", "wait", None)
            self.assertEqual(defeated["health"], 0)
            self.assertEqual(defeated["instance"]["status"], "defeated")
            self.assertEqual(self.world("west")["instance"]["status"], "active")
            respawned = self.command("north", "respawn", None)
            self.assertEqual((respawned["scene"], respawned["position"]), ("lab-entry", [0, 0, 0]))
            self.assertEqual(respawned["last_instance"], {"id": shared_id, "status": "defeated"})
            self.command("west", "move", [1, 0, 0])
            victory = self.command("west", "use_skill", "annex-guard", skill="strike")
            self.assertEqual(victory["last_instance"], {"id": shared_id, "status": "cleared"})

    def test_party_heal_uses_one_tonic_and_rolls_back_both_roles_before_receipt(self):
        """Heal only a nearby admitted member and preserve the original receipt."""
        action, key = "heal_party_member", "annex-heal"
        with self.serve():
            self.reach_annex("north", "west", "south")
            party = self.join_party("north", "west")
            self.command("north", "party_travel", "annex-gate")
            target = {"role_id": self.roles["west"], "item": "tonic"}
            unavailable = {"error": "party_heal_target_unavailable"}
            self.assertEqual(self.command("north", action, target, status=409), unavailable)
            self.assertEqual(
                self.command("north", action, target | {"role_id": self.roles["south"]}, status=409), unavailable
            )
            self.command("west", "travel", "annex-gate")
            self.assertEqual(self.command("north", action, target, status=409), unavailable)
            self.command("west", "travel", "annex-exit")
            self.command("west", "party_travel", "annex-gate")
            self.assertEqual(self.command("north", action, target, status=409), {"error": "health_full"})
            for x in (1, 2, 3):
                self.command("west", "move", [x, 0, 0])
            self.command("west", "wait", None)
            self.assertEqual(self.command("north", action, target, status=409), {"error": "party_heal_out_of_range"})
            for x in (2, 1):
                self.command("west", "move", [x, 0, 0])
            before_sender, before_peer = self.world("north"), self.world("west")
            self.assertEqual(before_peer["health"], before_peer["max_health"] - 1)
            self.assertEqual(
                self.command("north", action, target | {"item": "fiber"}, status=409), {"error": "item_not_usable"}
            )
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_party_heal_receipt BEFORE INSERT ON campaign_requests
                    WHEN NEW.request_id = 'annex-heal' BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(
                self.command("north", action, target, request_id=key, status=503), {"error": "storage_unavailable"}
            )
            self.assertEqual((self.world("north"), self.world("west")), (before_sender, before_peer))
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("DROP TRIGGER skip_party_heal_receipt")
            receipt = self.command("north", action, target, request_id=key)
            self.assertEqual(receipt["items"].get("tonic", 0), before_sender["items"]["tonic"] - 1)
            self.assertEqual(self.world("west")["health"], before_peer["max_health"])

        with self.serve():
            for player in ("north", "west", "south"):
                self.enter(player)
            hurt = self.command("west", "wait", None)
            self.assertEqual(self.command("north", action, target, request_id=key), receipt)
            self.assertEqual(self.world("west"), hurt)
            self.leave("west", party)
            self.assertEqual(self.command("north", action, target, status=409), unavailable)

    def test_shared_vault_requires_two_members_only_when_opened(self):
        """Check admission before opening and preserve a surviving member's return."""
        with self.serve():
            self.reach_vault("north", "study-gate")
            self.reach_vault("west", "vault-gate")
            self.reach_vault("south", "study-gate")
            party_id = self.act("north", "invite", self.roles["west"])["party"]["id"]
            (invitation,) = self.party("west")["invitations"]
            before = self.world("north")
            denied = self.command("north", "party_travel", "study-gate", request_id="open-vault", status=409)
            self.assertEqual(denied, {"error": "party_too_small"})
            self.assertEqual(self.world("north"), before)
            with closing(sqlite3.connect(self.database)) as database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM party_instances").fetchone()[0], 0)

            solo = self.command("south", "travel", "study-gate")["instance"]
            self.act("west", "accept", invitation["id"])
            opened = self.command("north", "party_travel", "study-gate", request_id="open-vault")["instance"]
            self.assertNotEqual(opened["id"], solo["id"])
            member = self.command("west", "party_travel", "vault-gate")["instance"]
            for field in ("id", "phase", "deadline"):
                self.assertEqual(member[field], opened[field])
            self.leave("north", party_id)
            self.assertEqual(self.world("west")["instance"], member)
            returned = self.command("west", "travel", "vault-exit")
            self.assertEqual((returned["scene"], returned["position"]), ("lab-field", [6, 0, 0]))

        with self.serve():
            self.enter("west")
            self.assertEqual(self.party("west")["party"]["leader_id"], self.roles["west"])
            self.assertEqual(self.command("west", "party_travel", "vault-gate")["instance"], member)
            self.command("west", "travel", "vault-exit")
            self.now = opened["deadline"]
            denied = self.command("west", "party_travel", "vault-gate", status=409)
            self.assertEqual(denied, {"error": "party_too_small"})
            self.assertIsNone(self.world("west")["instance"])

    def test_authored_vault_counts_members_in_the_entrance_scene(self):
        """Require a present leader and three accepted local roles to open the author copy.

        Check that refusals leave SQLite unchanged and that every admitted role
        uses the existing shared instance.
        """
        vault = CONTENT["scenes"]["lab-vault"]
        scenes = CONTENT["scenes"] | {
            "lab-vault": vault | {"party_min_members": 3, "party_entry_same_scene": True},
        }
        gate = "study-gate"

        def denied(player, reason):
            """Verify a refusal preserves the instance, positions and action receipts."""
            with closing(sqlite3.connect(self.database)) as database:
                before = tuple(database.iterdump())
                reply = self.command(player, "party_travel", gate, request_id="open-vault", status=409)
                self.assertEqual(reply, {"error": reason})
                self.assertEqual(tuple(database.iterdump()), before)

        with patch.dict(CONTENT, {"scenes": scenes}), self.serve():
            for player in ("north", "west"):
                self.reach_vault(player, gate)
            self.reach_vault("south", "vault-gate")
            party_id = self.join_party("north", "west")
            self.act("north", "invite", self.roles["south"])
            denied("north", "party_too_small")

            (invitation,) = self.party("south")["invitations"]
            self.act("south", "accept", invitation["id"])
            self.assertEqual(self.world("south")["scene"], "lab-field")
            denied("north", "party_too_small")
            denied("west", "leader_required")

            for x in range(5, -1, -1):
                self.command("south", "move", [x, 0, 0])
            self.command("south", "travel", "entry-path")
            denied("west", "leader_required")
            opened = self.command("north", "party_travel", gate, request_id="open-vault")["instance"]
            joined = self.command("west", "party_travel", gate)["instance"]
            self.assertEqual(joined, opened)
            self.assertIsNone(self.world("south")["instance"])
            for x, z in ((3, 0), (2, 0), (1, 0), (0, 0), (0, 1), (0, 2)):
                self.command("south", "move", [x, 0, z])
            self.assertEqual(self.command("south", "party_travel", gate)["instance"], opened)
            with closing(sqlite3.connect(self.database)) as database:
                rows = database.execute("SELECT id, party_id FROM party_instances").fetchall()
            self.assertEqual(rows, [(opened["id"], party_id)])

    def test_shared_vault_checks_the_entering_roles_level(self):
        """Reject low-level roles at opening and joining, then allow the same requests."""
        vault = CONTENT["scenes"]["lab-vault"]
        scenes = CONTENT["scenes"] | {"lab-vault": vault | {"party_min_level": 2}}
        gate = "study-gate"
        with patch.dict(CONTENT, {"scenes": scenes}), self.serve():
            for player in ("north", "west"):
                self.reach_vault(player, gate)
            self.join_party("north", "west")

            with closing(sqlite3.connect(self.database)) as database:
                with database:
                    database.execute("UPDATE campaign_state SET state = json_set(state, '$.xp', 9)")
                entries = []
                for player, key in (("north", "open-vault"), ("west", "join-vault")):
                    before = tuple(database.iterdump())
                    denied = self.command(player, "party_travel", gate, request_id=key, status=409)
                    self.assertEqual(denied, {"error": "party_level_required"})
                    self.assertEqual(tuple(database.iterdump()), before)
                    with database:
                        database.execute(
                            """
                            UPDATE campaign_state SET state = json_set(state, '$.xp', 10)
                            WHERE character_id = ?
                        """,
                            (self.roles[player],),
                        )
                    entries.append(self.command(player, "party_travel", gate, request_id=key)["instance"])
                self.assertEqual(entries[0], entries[1])

    def test_shared_vault_limits_new_admissions_to_the_party_size(self):
        vault = CONTENT["scenes"]["lab-vault"]
        scenes = CONTENT["scenes"] | {"lab-vault": vault | {"party_max_members": 2}}
        with patch.dict(CONTENT, {"scenes": scenes}), self.serve():
            self.reach_vault("north", "study-gate")
            self.reach_vault("west", "vault-gate")
            self.reach_vault("south", "study-gate")
            party_id = self.join_party("north", "west")
            self.join_party("north", "south")

            too_large = {"error": "party_too_large"}
            before = self.world("north")
            opened = self.command("north", "party_travel", "study-gate", request_id="open-vault", status=409)
            self.assertEqual(opened, too_large)
            self.assertEqual(self.world("north"), before)
            with closing(sqlite3.connect(self.database)) as database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM party_instances").fetchone()[0], 0)

            self.leave("south", party_id)
            opened = self.command("north", "party_travel", "study-gate", request_id="open-vault")["instance"]
            west = self.command("west", "party_travel", "vault-gate")
            self.assertEqual(west["instance"]["id"], opened["id"])
            self.join_party("north", "south")
            before = self.world("south")
            denied = self.command("south", "party_travel", "study-gate", request_id="join-vault", status=409)
            self.assertEqual(denied, too_large)
            self.assertEqual(self.world("south"), before)
            self.assertEqual(self.world("north")["instance"], opened)
            self.assertEqual(self.world("west"), west)

            self.leave("west", party_id)
            joined = self.command("south", "party_travel", "study-gate", request_id="join-vault")["instance"]
            self.assertEqual(joined, opened)

    def test_two_portals_switch_with_the_shared_phase_and_keep_their_state_after_restart(self):
        """Use a teammate's phase transition to change two authored portal routes."""
        early, late = "survey-path", "service-path"
        vault = CONTENT["scenes"]["lab-vault"]
        portals = vault["portals"] | {
            early: {"at": [0, 0], "scene": "lab-vault", "arrival": [1, 0], "instance_phase": "entry"},
            late: {"at": [0, 0], "scene": "lab-vault", "arrival": [0, 1], "instance_phase": "warden"},
        }
        profile = {"scenes": CONTENT["scenes"] | {"lab-vault": vault | {"portals": portals}}}
        with patch.dict(CONTENT, profile):
            with self.serve():
                for player in ("north", "west"):
                    self.reach_vault(player, "study-gate")
                self.join_party("north", "west")
                original = self.command("north", "party_travel", "study-gate")["instance"]
                state = self.command("west", "party_travel", "study-gate")
                self.assertEqual(self.command("west", "travel", late, status=409), {"error": "portal_locked"})
                self.assertEqual(self.world("west")["position"], state["position"])
                gates = {portal["id"]: portal for portal in state["portals"]}
                self.assertTrue(gates[early]["phase_open"])
                self.assertFalse(gates[late]["phase_open"])
                self.assertNotIn("phase_open", gates["vault-exit"])
                self.assertEqual(self.command("west", "travel", early)["position"], [1, 0, 0])
                self.command("north", "equip", "copper-tool")
                for x in (1, 2):
                    self.command("north", "move", [x, 0, 0])
                changed = self.command("north", "use_skill", "vault-sentinel", skill="strike")
                self.assertEqual(changed["instance"]["phase"], "warden")

            with self.serve():
                restored = self.enter("west")["campaign"]
                self.assertEqual(restored["instance"]["id"], original["id"])
                self.assertEqual(restored["instance"]["phase"], "warden")
                gates = {portal["id"]: portal for portal in restored["portals"]}
                self.assertFalse(gates[early]["phase_open"])
                self.assertTrue(gates[late]["phase_open"])
                self.assertEqual(self.command("west", "travel", early, status=409), {"error": "portal_locked"})
                self.assertEqual(self.world("west")["position"], restored["position"])
                self.assertEqual(self.command("west", "travel", late)["position"], [0, 0, 1])

    def test_victory_portals_preserve_the_shared_result_and_distinct_destinations(self):
        """Use two routes after shared victory and keep the original return point."""
        inside, outside = "clear-passage", "clear-exit"
        vault = CONTENT["scenes"]["lab-vault"]
        portals = vault["portals"] | {
            inside: {"at": [0, 0], "scene": "lab-vault", "arrival": [0, 1], "requires_clear": True},
            outside: {"at": [0, 0], "scene": "lab-overlook", "arrival": [1, 0], "requires_clear": True},
        }
        profile = {"scenes": CONTENT["scenes"] | {"lab-vault": vault | {"portals": portals}}}

        with patch.dict(CONTENT, profile):
            with self.serve():
                for player, entrance in (("north", "study-gate"), ("west", "vault-gate")):
                    self.reach_vault(player, entrance)
                self.join_party("north", "west")
                first = self.command("north", "party_travel", "study-gate")["instance"]
                self.command("west", "party_travel", "vault-gate")
                for portal in (inside, outside):
                    self.assertEqual(self.command("west", "travel", portal, status=409), {"error": "portal_locked"})
                self.now = first["deadline"]
                for player, scene, position in (("north", "lab-entry", [0, 0, 2]), ("west", "lab-field", [6, 0, 0])):
                    expired = self.command(player, "travel", outside)
                    self.assertEqual((expired["scene"], expired["position"]), (scene, position))
                    self.assertEqual(expired["last_instance"], {"id": first["id"], "status": "timeout"})
                    self.assertIsNone(expired["instance"])
                    self.assertEqual(self.command(player, "travel", inside, status=404), {"error": "portal_not_found"})

                second = self.command("north", "party_travel", "study-gate")["instance"]
                self.assertNotEqual(second["id"], first["id"])
                self.command("west", "party_travel", "vault-gate")
                self.command("north", "equip", "copper-tool")
                for x in (1, 2):
                    self.command("north", "move", [x, 0, 0])
                self.command("north", "use_skill", "vault-sentinel", skill="strike")
                self.assertEqual(self.command("west", "travel", inside, status=409), {"error": "portal_locked"})
                for x in (3, 4):
                    self.command("north", "move", [x, 0, 0])
                self.command("north", "use_skill", "vault-keeper", skill="strike")
                self.command("north", "use_skill", "vault-keeper", skill="strike")
                for x in (3, 2, 1):
                    self.command("north", "move", [x, 0, 0])

                cleared = {"id": second["id"], "status": "cleared"}
                restored = self.world("west")
                self.assertEqual(restored["last_instance"], cleared)
                gates = {portal["id"]: portal for portal in restored["portals"]}
                for portal in (inside, outside):
                    self.assertTrue(gates[portal]["phase_open"])
                shifted = self.command("west", "travel", inside)
                self.assertEqual((shifted["scene"], shifted["position"]), ("lab-vault", [0, 0, 1]))
                self.assertEqual(shifted["instance"], restored["instance"])
                returned = self.command("west", "travel", "vault-exit")
                self.assertEqual((returned["scene"], returned["position"]), ("lab-field", [6, 0, 0]))
                self.assertEqual(returned["last_instance"], cleared)
                departed = self.command("north", "travel", outside)
                self.assertEqual((departed["scene"], departed["position"]), ("lab-overlook", [1, 0, 0]))
                self.assertIsNone(departed["instance"])
                self.assertEqual(departed["last_instance"], cleared)
                self.reach_vault("south", "study-gate")
                self.command("south", "travel", "study-gate")
                self.assertEqual(self.command("south", "travel", outside, status=409), {"error": "portal_locked"})

            with self.serve():
                restored = self.enter("north")["campaign"]
                self.assertEqual((restored["scene"], restored["position"]), ("lab-overlook", [1, 0, 0]))
                self.assertEqual(restored["last_instance"], cleared)
                self.assertIsNone(restored["instance"])

    def test_failed_party_leave_preserves_active_vault_until_member_retries(self):
        """Keep the shared phase and roster when a membership removal is skipped."""
        with self.serve():
            self.reach_vault("north", "study-gate")
            self.reach_vault("west", "vault-gate")
            party = self.join_party("north", "west")
            self.command("north", "party_travel", "study-gate")
            self.command("west", "party_travel", "vault-gate")
            self.command("north", "equip", "copper-tool")
            for x in (1, 2):
                self.command("north", "move", [x, 0, 0])
            self.command("north", "use_skill", "vault-sentinel", skill="strike")
            self.enter("south")
            self.act("north", "invite", self.roles["south"])
            before = {player: (self.party(player), self.world(player)) for player in ("north", "west")}
            self.assertEqual(before["west"][1]["instance"]["phase"], "warden")

            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_party_leave BEFORE DELETE ON party_members
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            for player in ("west", "north"):
                with self.subTest(player=player):
                    self.assertEqual(self.leave(player, party, status=503), {"error": "storage_unavailable"})
                    self.assertEqual({name: (self.party(name), self.world(name)) for name in before}, before)

        with self.serve():
            for player, (membership, state) in before.items():
                self.assertEqual(self.enter(player)["campaign"], state)
                self.assertEqual(self.party(player), membership)
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("DROP TRIGGER skip_party_leave")

            self.assertEqual(self.leave("west", party), {"party": None, "invitations": []})
            returned = self.world("west")
            self.assertEqual(
                (returned["scene"], returned["position"], returned["instance"]), ("lab-field", [6, 0, 0], None)
            )
            self.assertEqual(self.party("north")["party"]["leader_id"], self.roles["north"])
            self.assertEqual(self.world("north"), before["north"][1])
            self.assertEqual(
                self.command("west", "party_travel", "vault-gate", status=409), {"error": "party_required"}
            )

    def test_former_leader_can_reenter_after_accepting_a_fresh_membership(self):
        """Recover shared progress through a fresh portal without restoring the old membership."""
        with self.serve():
            self.reach_vault("north", "study-gate")
            self.reach_vault("west", "vault-gate")
            self.reach_vault("south", "study-gate")
            party = self.join_party("north", "west")
            instance = self.command("north", "party_travel", "study-gate")["instance"]
            self.assertEqual(instance["return_to"], {"scene": "lab-entry", "position": [0, 0, 2]})
            self.assertEqual(
                self.command("west", "party_travel", "vault-gate")["instance"],
                instance
                | {
                    "return_to": {"scene": "lab-field", "position": [6, 0, 0]},
                },
            )
            solo = self.command("south", "travel", "study-gate")
            self.assertNotEqual(solo["instance"]["id"], instance["id"])
            for x in (1, 2, 3):
                self.command("west", "move", [x, 0, 0])
            self.command("west", "use_skill", "vault-sentinel", skill="strike")
            self.command("west", "use_skill", "vault-sentinel", skill="strike")
            self.command("west", "move", [4, 0, 0])
            damaged = self.command("west", "use_skill", "vault-keeper", skill="strike")
            self.assertEqual(damaged["instance"]["phase"], "warden")
            self.assertEqual(self.world("north")["monsters"], damaged["monsters"])
            old_membership = self.party("north")["membership_id"]
            old_leave = {
                "character_id": self.roles["north"],
                "action": "leave",
                "target": party,
                "membership_id": old_membership,
            }
            self.call("north", "POST", "/world/party", old_leave)
            abandoned = self.world("north")
            self.assertEqual((abandoned["scene"], abandoned["position"]), ("lab-entry", [0, 0, 2]))
            self.assertIsNone(abandoned["instance"])
            self.assertEqual(abandoned["last_instance"], {"id": instance["id"], "status": "abandoned"})
            self.assertEqual(self.party("west")["party"]["leader_id"], self.roles["west"])
            self.act("west", "invite", self.roles["north"])
            (invitation,) = self.party("north")["invitations"]
            self.assertEqual(
                self.command("north", "party_travel", "study-gate", status=409), {"error": "party_required"}
            )
            self.assertEqual(self.world("north"), abandoned)
            self.act("north", "accept", invitation["id"])
            self.assertNotEqual(self.party("north")["membership_id"], old_membership)
            self.assertIsNone(self.world("north")["instance"])

        self.now += 3
        with self.serve():
            self.assertEqual(self.enter("north")["campaign"], abandoned)
            west = self.enter("west")["campaign"]
            self.assertEqual(west["instance"], damaged["instance"] | {"remaining": 57})
            entrant = self.command("north", "party_travel", "study-gate")
            self.assertEqual(entrant["instance"], west["instance"] | {"return_to": instance["return_to"]})
            self.assertEqual(entrant["monsters"], damaged["monsters"])
            self.assertEqual(entrant["quests"]["vault-trial"]["progress"], [0])
            self.call("north", "POST", "/world/party", old_leave, status=409)
            self.assertEqual(self.world("north"), entrant)
            self.assertEqual(self.party("west")["party"]["leader_id"], self.roles["west"])
            outsider = self.enter("south")["campaign"]
            self.assertEqual(outsider["instance"], solo["instance"] | {"remaining": 57})
            self.assertEqual(outsider["monsters"], solo["monsters"])
            with closing(sqlite3.connect(self.database)) as database:
                self.assertEqual(
                    database.execute(
                        """
                    SELECT id, phase, deadline FROM party_instances WHERE party_id = ?
                """,
                        (party,),
                    ).fetchall(),
                    [(instance["id"], "warden", instance["deadline"])],
                )

    def test_vault_shares_damage_phase_and_objective_across_two_entrances(self):
        """Restore the shared victory and grant each eligible survivor one quest reward."""
        quest = "vault-trial"
        participants = (
            ("north", "lab-entry", [0, 0, 2]),
            ("west", "lab-field", [6, 0, 0]),
        )
        with self.serve():
            self.reach_vault("north", "study-gate")
            self.reach_vault("west", "vault-gate")
            self.reach_vault("south", "study-gate")
            party_id = self.join_party("north", "west")
            opened = self.command("north", "party_travel", "study-gate")["instance"]
            joined = self.command("west", "party_travel", "vault-gate")["instance"]
            for field in ("id", "phase", "deadline"):
                self.assertEqual(joined[field], opened[field], field)
            for player in ("north", "west"):
                for x in (1, 2, 3):
                    self.command(player, "move", [x, 0, 0])
                self.command(player, "move", [4, 0, 0], status=409)

            injured = self.command("north", "use_skill", "vault-sentinel", skill="strike")
            self.assertEqual(injured["monsters"][0]["health"], 2)
            self.assertEqual(self.world("west")["monsters"], injured["monsters"])
            self.command("west", "use_skill", "vault-sentinel", skill="strike")
            self.assertEqual(self.world("north")["instance"]["phase"], "warden")
            for player in ("north", "west"):
                self.command(player, "move", [4, 0, 0])
            self.command("north", "use_skill", "vault-keeper", skill="strike")
            self.command("north", "use_skill", "vault-keeper", skill="strike")
            self.command("west", "use_skill", "vault-keeper", skill="strike")

        with self.serve():
            before_claim = {}
            for player, scene, coords in participants:
                restored = self.enter(player)["campaign"]
                self.assertEqual(restored["quests"][quest], {"status": "active", "progress": [1]})
                self.assertEqual(restored["last_instance"], {"id": opened["id"], "status": "cleared"})
                self.assertIsNone(restored["instance"])
                self.assertEqual((restored["scene"], restored["position"]), (scene, coords))
                if scene == "lab-field":
                    for x in range(5, 0, -1):
                        self.command(player, "move", [x, 0, 0])
                    self.command(player, "travel", "entry-path")
                else:
                    for z in range(2, -1, -1):
                        self.command(player, "move", [0, 0, z])
                before_claim[player] = self.world(player)

            rewards = {}
            for player, before in before_claim.items():
                self.assertEqual(self.world(player), before)
                claimed = self.command(player, "turn_in", quest, request_id="vault-reward")
                self.assertEqual(claimed["quests"][quest], {"status": "complete", "progress": [1]})
                self.assertEqual((claimed["xp"], claimed["coins"]), (before["xp"] + 12, before["coins"] + 8))
                self.assertEqual(claimed["items"], before["items"] | {"tonic": before["items"]["tonic"] + 1})
                self.assertEqual(self.command(player, "turn_in", quest, request_id="vault-reward"), claimed)
                self.assertEqual(self.command(player, "turn_in", quest, status=409), {"error": "quest_not_active"})
                rewards[player] = claimed

            outsider = self.enter("south")["campaign"]
            self.assertEqual(
                self.command("south", "party_travel", "study-gate", status=409), {"error": "party_required"}
            )
            self.assertEqual(self.join_party("north", "south"), party_id)
            self.assertEqual(
                self.command("south", "party_travel", "study-gate", status=409), {"error": "leader_required"}
            )
            self.assertIsNone(outsider["instance"])
            self.assertEqual(self.world("south"), outsider)
            for z in (1, 0):
                self.command("south", "move", [0, 0, z])
            before = self.world("south")
            self.assertEqual(before["quests"][quest], {"status": "active", "progress": [0]})
            self.assertEqual(self.command("south", "turn_in", quest, status=409), {"error": "quest_incomplete"})
            self.assertEqual(self.world("south"), before)

        with self.serve():
            for player, claimed in rewards.items():
                self.assertEqual(self.enter(player)["campaign"], claimed)
                self.assertEqual(self.command(player, "turn_in", quest, request_id="vault-reward"), claimed)

    def test_scene_chat_is_scoped_to_the_current_scene_and_instance(self):
        """Share chat with the current instance while isolating private copies."""
        route = "/world/chat"
        with self.serve():
            self.reach_annex("north", "west", "south")
            party_id = self.join_party("north", "west")
            public = {"author": {"id": self.roles["west"], "name": "west"}, "text": "At the entrance"}
            self.assertEqual(
                self.call("west", "POST", route, {"text": public["text"]}, status=201), {"message": public}
            )
            self.assertEqual(self.call("north", "GET", route), {"messages": [public]})

            shared = self.command("north", "party_travel", "annex-gate")
            other = self.command("south", "travel", "annex-gate")
            self.assertEqual((shared["scene"], other["scene"]), ("lab-annex", "lab-annex"))
            self.assertNotEqual(shared["instance"]["id"], other["instance"]["id"])
            self.assertEqual(self.call("north", "GET", route), {"messages": []})
            private = {"author": {"id": self.roles["north"], "name": "north"}, "text": "Внутри"}
            message = {"text": " Внутри ", "author": public["author"], "scene": "lab-entry"}
            self.assertEqual(self.call("north", "POST", route, message, status=201), {"message": private})
            self.assertEqual(self.call("west", "GET", route), {"messages": [public]})
            self.assertEqual(self.call("south", "GET", route), {"messages": []})

            joined = self.command("west", "party_travel", "annex-gate")
            self.assertEqual(joined["instance"]["id"], shared["instance"]["id"])
            self.assertEqual(self.call("west", "GET", route), {"messages": [private]})
            self.leave("west", party_id)
            self.assertEqual(self.call("west", "GET", route), {"messages": [public]})

    def test_scene_chat_frame_belongs_to_the_role_that_completed_the_intro(self):
        """Publish the selected role's earned frame and restore its access on login."""
        route = "/world/chat"
        frame_id = "guide-service"
        framed = {"text": "Guide complete", "frame": frame_id}
        locked = {"error": "chat_frame_locked"}
        viewers = ("west", "south")
        with self.serve():
            for player in ACCOUNTS:
                self.enter(player)
            self.assertEqual(self.call("north", "POST", route, framed, status=403), locked)
            self.assertEqual(
                self.call("north", "POST", route, framed | {"frame": []}, status=400), {"error": "invalid_chat_frame"}
            )
            self.assertEqual(
                self.call("north", "POST", route, framed | {"frame": "unknown"}, status=404),
                {"error": "chat_frame_not_found"},
            )
            for viewer in viewers:
                self.assertEqual(self.call(viewer, "GET", route), {"messages": []})
            catalog = self.call("north", "GET", "/world/catalog")
            self.assertEqual(catalog["chat_frames"][frame_id], {"requires": "lab-meet-guide"})

            old = {"author": {"id": self.roles["west"], "name": "west"}, "text": "Hello"}
            self.assertEqual(self.call("west", "POST", route, {"text": old["text"]}, status=201), {"message": old})
            self.command("north", "talk", "lab-guide")
            alternate = self.call("north", "POST", "/characters", {"name": "Alternate Writer"}, status=201)
            self.call("north", "POST", "/world/enter", {"character_id": alternate["id"], "locale": "EN"})
            self.assertEqual(self.call("north", "POST", route, framed, status=403), locked)
            self.assertEqual(self.call("west", "POST", route, framed, status=403), locked)

            self.enter("north")
            awarded = framed | {"author": {"id": self.roles["north"], "name": "north"}}
            self.assertEqual(
                self.call("north", "POST", route, framed | {"author": old["author"]}, status=201), {"message": awarded}
            )
            for viewer in viewers:
                self.assertEqual(self.call(viewer, "GET", route), {"messages": [old, awarded]})

        with self.serve():
            for player in ACCOUNTS:
                self.enter(player)
            self.assertEqual(self.call("north", "POST", route, framed, status=201), {"message": awarded})
            for viewer in viewers:
                self.assertEqual(self.call(viewer, "GET", route), {"messages": [awarded]})

    def test_scene_chat_links_only_items_the_selected_role_owns(self):
        """Publish a public item ID after checking ownership in the chat's current scope."""
        route = "/world/chat"
        linked = {"text": "Found a reed", "item_link": "reed"}
        unowned = {"error": "chat_item_not_owned"}
        viewers = ("west", "south")
        with self.serve():
            for player in ACCOUNTS:
                self.enter(player)
            self.assertEqual(self.call("north", "POST", route, linked, status=403), unowned)
            for bad_link in (None, [], "unknown"):
                with self.subTest(bad_link=bad_link):
                    invalid = self.call("north", "POST", route, linked | {"item_link": bad_link}, status=400)
                    self.assertEqual(invalid, {"error": "invalid_chat_item_link"})

            plain = {"author": {"id": self.roles["west"], "name": "west"}, "text": "Hello"}
            self.assertEqual(self.call("west", "POST", route, {"text": plain["text"]}, status=201), {"message": plain})
            self.command("north", "talk", "lab-guide")
            for x in range(1, 5):
                self.command("north", "move", [x, 0, 0])
            self.command("north", "travel", "field-path")
            self.command("north", "move", [1, 0, 0])
            self.command("north", "gather", "reed-bank")
            self.command("north", "move", [0, 0, 0])
            self.command("north", "travel", "entry-path")

            alternate = self.call("north", "POST", "/characters", {"name": "Alternate Writer"}, status=201)
            self.call("north", "POST", "/world/enter", {"character_id": alternate["id"], "locale": "EN"})
            self.assertEqual(self.call("north", "POST", route, linked, status=403), unowned)
            self.assertEqual(self.call("west", "POST", route, linked, status=403), unowned)
            self.enter("north")

            item = linked | {"author": {"id": self.roles["north"], "name": "north"}}
            self.assertEqual(self.call("north", "POST", route, linked, status=201), {"message": item})
            framed = {"text": "From the guide", "item_link": "reed", "frame": "guide-service"}
            decorated = framed | {"author": item["author"]}
            forged = framed | {"author": plain["author"], "quantity": 99, "guid": "private"}
            self.assertEqual(self.call("north", "POST", route, forged, status=201), {"message": decorated})
            for viewer in viewers:
                self.assertEqual(self.call(viewer, "GET", route), {"messages": [plain, item, decorated]})
            catalog = self.call("south", "GET", "/world/catalog")
            self.assertEqual(catalog["items"][item["item_link"]], {"sell": 1})

            self.command("south", "talk", "lab-guide")
            for x in range(1, 5):
                self.command("south", "move", [x, 0, 0])
            self.command("south", "travel", "field-path")
            self.assertEqual(self.call("south", "GET", route), {"messages": []})

    def test_scene_chat_uses_authenticated_roles_current_quest_phase(self):
        """Separate chat within one instance and restore the role's phase after login."""
        route = "/world/chat"
        with self.serve():
            _, instance_id = self.begin_annex_survey()
            self.reach_annex("south", quest="annex-survey")
            self.command("south", "travel", "annex-gate")
            self.command("south", "talk", "annex-surveyor")

            report = self.call("north", "POST", route, {"text": "Report ready", "phase": [0, 0]}, status=201)["message"]
            self.assertEqual(self.call("west", "GET", route), {"messages": []})
            self.assertEqual(self.call("south", "GET", route), {"messages": []})
            explicit = self.call("west", "GET", f"{route}?character_id={self.roles['north']}", status=404)
            self.assertEqual(explicit, {"error": "unknown_route"})
            waiting = self.call("west", "POST", route, {"text": "Waiting for instructions"}, status=201)["message"]
            self.assertEqual(self.call("north", "GET", route), {"messages": [report]})

            self.call("west", "DELETE", "/session")
            self.call("west", "GET", route, status=401)
            status, session = request(self.port, "POST", "/session", ACCOUNTS["west"])
            self.assertEqual(status, 201)
            self.tokens["west"] = session["token"]
            self.call("west", "GET", route, status=409)
            self.assertEqual(self.enter("west")["campaign"]["instance"]["id"], instance_id)
            self.assertEqual(self.call("west", "GET", route), {"messages": [waiting]})

            self.command("west", "talk", "annex-surveyor")
            self.assertEqual(self.call("west", "GET", route), {"messages": [report]})
            self.command("north", "talk", "annex-coordinator")
            self.assertEqual(self.call("north", "GET", route), {"messages": []})
            self.assertEqual(self.call("west", "GET", route), {"messages": []})
            closing_note = self.call("north", "POST", route, {"text": "Survey complete"}, status=201)["message"]
            self.assertEqual(self.call("west", "GET", route), {"messages": [closing_note]})
            self.assertEqual(self.call("south", "GET", route), {"messages": []})

        with self.serve():
            for name in ACCOUNTS:
                self.enter(name)
                self.assertEqual(self.call(name, "GET", route), {"messages": []})
            resumed = self.call("west", "POST", route, {"text": "Debrief resumed"}, status=201)["message"]
            self.assertEqual(self.call("north", "GET", route), {"messages": [resumed]})
            self.assertEqual(self.call("south", "GET", route), {"messages": []})
            for name in ("north", "south"):
                self.command(name, "travel", "annex-exit")
            outside = self.call("north", "POST", route, {"text": "Back outside"}, status=201)["message"]
            self.assertEqual(self.call("south", "GET", route), {"messages": [outside]})
            self.assertEqual(self.call("west", "GET", route), {"messages": [resumed]})

    def test_scene_chat_emotes_share_text_scope_and_history_limit(self):
        """Use one scoped history for authored reactions and ordinary text."""
        route = "/world/chat"
        with self.serve():
            _, instance_id = self.begin_annex_survey()
            self.reach_annex("south", quest="annex-survey")
            author = {"id": self.roles["north"], "name": "north"}
            text = {"author": author, "text": "Ready"}
            acknowledged = {"author": author, "emote": "acknowledge"}
            celebrated = {"author": author, "emote": "celebrate"}
            self.assertEqual(self.call("north", "POST", route, {"text": " Ready "}, status=201), {"message": text})
            for message in (acknowledged, celebrated):
                self.assertEqual(
                    self.call("north", "POST", route, {"emote": message["emote"]}, status=201), {"message": message}
                )
            rejected = {
                "unlisted": (404, "chat_emote_not_found"),
                "x" * 64: (404, "chat_emote_not_found"),
                "x" * 65: (400, "invalid_chat_emote"),
            }
            for code, (status, error) in rejected.items():
                self.assertEqual(self.call("north", "POST", route, {"emote": code}, status=status), {"error": error})
            history = [text, acknowledged, celebrated]
            self.assertEqual(self.call("north", "GET", route), {"messages": history})
            self.assertEqual(self.call("west", "GET", route), {"messages": []})
            self.assertEqual(self.call("south", "GET", route), {"messages": []})
            self.command("west", "talk", "annex-surveyor")
            self.assertEqual(self.call("west", "GET", route), {"messages": history})
            second = self.command("south", "travel", "annex-gate")["instance"]
            self.assertNotEqual(second["id"], instance_id)
            self.command("south", "talk", "annex-surveyor")
            self.assertEqual(self.call("south", "GET", route), {"messages": []})

            for index in range(61):
                message = self.call("north", "POST", route, {"text": f"Note {index}"}, status=201)["message"]
                history.append(message)
            self.assertEqual(len(history), 64)
            self.assertEqual(self.call("west", "GET", route), {"messages": history})
            self.call("north", "POST", route, {"emote": "celebrate"}, status=201)
            self.assertEqual(self.call("west", "GET", route), {"messages": history[1:] + [celebrated]})

    def test_casting_from_skill_bar_updates_the_shared_instance(self):
        """Publish the same shared victory when the actor casts from a slot."""
        with self.serve():
            self.reach_annex("north", "west")
            self.join_party("north", "west")
            self.command("north", "party_travel", "annex-gate")
            self.command("west", "party_travel", "annex-gate")
            self.command("north", "skill_assign", {"slot": 1, "skill": "strike"})
            self.command("north", "move", [1, 0, 0])
            won = self.command("north", "skill_use", {"slot": 1, "monster": "annex-guard"})
            self.assertEqual(won["instance"]["status"], "cleared")
            self.assertEqual(self.world("west")["instance"]["status"], "cleared")
