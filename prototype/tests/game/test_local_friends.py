import os
import subprocess
import unittest
from base64 import b64decode, b64encode
from contextlib import closing, contextmanager
from pathlib import Path
from shutil import which
from sqlite3 import connect
from tempfile import TemporaryDirectory
from threading import Thread

from test_local_accounts import OTHER_KEY, together
from test_local_world import TEST_KEY, request

from pwm.api.local_world import LocalWorldServer

ACCOUNTS = {"sender": TEST_KEY, "recipient": OTHER_KEY, "outsider": "another-key-for-friend-tests-only"}
ROUTE = "/world/friends"
APPOINTMENT_ROUTE = "/world/partner/appointment"
APPOINTMENT_SLOT = {"starts_at": 1_020, "ends_at": 1_040}


class LocalFriendsTest(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.database = directory / "friends.sqlite3"
        self.now = 1_000

    @contextmanager
    def serve(self, proposal_seconds=None, *, appointment=None, accounts=ACCOUNTS):
        """Serve the same database with fresh sessions and a controlled clock.

        Args:
            proposal_seconds: Optional lifetime for new partnership proposals.
            appointment: Optional appointment slot for this server.
            accounts: Configured local test accounts.
        Yields:
            Control to the test while the server accepts requests.
        """
        with LocalWorldServer(
            self.database,
            port=0,
            accounts=accounts,
            partnership_proposal_seconds=proposal_seconds,
            partnership_appointment=appointment,
        ) as server:
            server.clock = lambda: self.now
            self.port = server.server_port
            worker = Thread(target=server.serve_forever)
            worker.start()
            try:
                self.tokens = {
                    name: self.call("POST", "/session", key, status=201)["token"] for name, key in accounts.items()
                }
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

    def friends(self, account):
        return self.call("GET", ROUTE, self.tokens[account])

    def act(self, account, action, target, *, status=200):
        body = {"action": action, "target": target}
        return self.call("POST", ROUTE, self.tokens[account], body, status=status)

    def test_scoped_chat_block_requests_do_not_change_a_local_block(self):
        """Refuse an explicit world scope without changing the matching local ID."""
        with self.serve():
            target = self.enter("sender")
            self.enter("recipient")
            reader = self.tokens["recipient"]
            for action, blocked in (("block", []), ("unblock", [target])):
                with self.subTest(action=action):
                    if blocked:
                        self.act("recipient", "block", target["id"])
                    body = {"action": action, "target": target["id"], "world_id": 41}
                    reply = self.call("POST", ROUTE, reader, body, status=400)
                    self.assertEqual(reply, {"error": "unsupported_chat_block_scope"})
                    self.assertEqual(self.friends("recipient")["blocked"], blocked)
            self.act("recipient", "unblock", target["id"])
            self.assertEqual(self.friends("recipient")["blocked"], [])

    def test_scene_chat_rechecks_the_readers_saved_block(self):
        """Hide scene text only for the reader who currently blocks its author."""
        path = "/world/chat"
        first = {"text": "Meet at the bridge"}
        later = {"text": "The bridge is clear"}
        own = {"text": "On my way"}
        with self.serve():
            sender, recipient, outsider = (self.enter(account) for account in ACCOUNTS)
            sender_token, recipient_token, outsider_token = (self.tokens[account] for account in ACCOUNTS)
            first_message = {"author": sender, **first}
            self.assertEqual(self.call("POST", path, sender_token, first, status=201), {"message": first_message})
            self.assertEqual(self.call("GET", path, recipient_token), {"messages": [first_message]})
            self.act("recipient", "block", sender["id"])
            self.assertEqual(self.call("GET", path, recipient_token), {"messages": []})
            own_message = {"author": recipient, **own}
            self.call("POST", path, recipient_token, own, status=201)
            later_message = {"author": sender, **later}
            self.call("POST", path, sender_token, later, status=201)
            self.assertEqual(self.call("GET", path, recipient_token), {"messages": [own_message]})
            complete = {"messages": [first_message, own_message, later_message]}
            self.assertEqual(self.call("GET", path, sender_token), complete)
            self.assertEqual(self.call("GET", path, outsider_token), complete)

        with self.serve():
            self.enter("sender", sender)
            self.enter("recipient", recipient)
            recipient_token = self.tokens["recipient"]
            self.call("POST", path, self.tokens["sender"], later, status=201)
            self.assertEqual(self.call("GET", path, recipient_token), {"messages": []})
            self.act("recipient", "unblock", sender["id"])
            self.assertEqual(self.call("GET", path, recipient_token), {"messages": [later_message]})

    def test_friend_inbox_delivers_one_saved_message_after_restart(self):
        """Recover one private message for the intended role after an offline send."""
        path = "/world/friends/inbox"
        with self.serve():
            sender, recipient, outsider = (self.enter(account) for account in ACCOUNTS)
            alternate = self.call("POST", "/characters", self.tokens["recipient"], {"name": "Scout"}, status=201)
            self.act("sender", "invite", recipient["id"])
            body = {"recipient_id": recipient["id"], "text": "Meet at the bridge", "request_id": "first"}
            self.assertEqual(
                self.call("POST", path, self.tokens["sender"], body, status=403),
                {"error": "friend_message_unavailable"},
            )
            self.act("recipient", "accept", sender["id"])
            self.call("DELETE", "/session", self.tokens["recipient"])
            receipt = self.call("POST", path, self.tokens["sender"], body)
            self.assertEqual(self.call("POST", path, self.tokens["sender"], body), receipt)
            self.assertEqual(
                self.call("POST", path, self.tokens["sender"], body | {"text": "Different"}, status=409),
                {"error": "request_id_reused"},
            )
            self.assertEqual(self.call("GET", path, self.tokens["sender"]), {"messages": []})

        with self.serve():
            for account, role in (("recipient", alternate), ("outsider", outsider)):
                self.enter(account, role)
                self.assertEqual(self.call("GET", path, self.tokens[account]), {"messages": []})
            self.enter("recipient", recipient)
            expected = {"messages": [{"id": receipt["id"], "author": sender, "text": body["text"]}]}
            self.assertEqual(self.call("GET", path, self.tokens["recipient"]), expected)
            self.enter("recipient", recipient)
            self.assertEqual(self.call("GET", path, self.tokens["recipient"]), expected)
            self.enter("sender", sender)
            self.assertEqual(self.call("POST", path, self.tokens["sender"], body), receipt)
            self.act("recipient", "block", sender["id"])
            self.assertEqual(
                self.call("POST", path, self.tokens["sender"], body | {"request_id": "blocked"}, status=403),
                {"error": "friend_message_unavailable"},
            )
            self.assertEqual(self.call("GET", path, self.tokens["recipient"]), {"messages": []})
            self.act("recipient", "unblock", sender["id"])
            self.assertEqual(self.call("GET", path, self.tokens["recipient"]), expected)

    def test_refused_audio_allows_text_fallback_and_a_separate_clip(self):
        """Keep rejected requests out of the inbox and reserve IDs only on delivery."""
        path = "/world/friends/inbox"
        with self.serve():
            sender, recipient = self.enter("sender"), self.enter("recipient")
            token = self.tokens["sender"]
            target = self.tokens["recipient"]
            self.act("sender", "invite", recipient["id"])
            key = {"recipient_id": recipient["id"], "request_id": "fallback"}
            audio = key | {"sample_id": "low-tone"}
            self.assertEqual(self.call("POST", path, token, audio, status=403), {"error": "friend_message_unavailable"})
            self.act("recipient", "accept", sender["id"])
            self.call("POST", path, token, audio | {"text": "Ready"}, status=400)
            self.assertEqual(self.call("GET", path, target), {"messages": []})
            text = self.call("POST", path, token, key | {"text": "Ready"})
            self.assertEqual(self.call("POST", path, token, audio, status=409), {"error": "request_id_reused"})
            clip = self.call("POST", path, token, audio | {"request_id": "signal"})

        with self.serve():
            self.enter("recipient", recipient)
            first, second = self.call("GET", path, self.tokens["recipient"])["messages"]
            self.assertEqual(first, {"author": sender, "id": text["id"], "text": "Ready"})
            self.assertEqual(second["id"], clip["id"])
            self.assertNotIn("text", second)
            self.assertEqual(second["audio"]["sample_id"], "low-tone")

    def test_friend_inbox_keeps_synthetic_audio_with_its_receipt_and_private_recipient(self):
        """Migrate old text, deliver one fixed sample offline, and recheck access on read."""
        path = "/world/friends/inbox"
        with self.serve():
            sender, recipient, outsider = (self.enter(account) for account in ACCOUNTS)
            alternate = self.call("POST", "/characters", self.tokens["recipient"], {"name": "Scout"}, status=201)
            self.act("sender", "invite", recipient["id"])
            self.act("recipient", "accept", sender["id"])
            text = {"recipient_id": recipient["id"], "request_id": "old-text", "text": "Ready"}
            legacy = self.call("POST", path, self.tokens["sender"], text)
        with closing(connect(self.database)) as database, database:
            if any(row[1] == "audio" for row in database.execute("PRAGMA table_info(local_friend_messages)")):
                database.execute("ALTER TABLE local_friend_messages DROP COLUMN audio")

        with self.serve():
            self.enter("sender", sender)
            sample = {"recipient_id": recipient["id"], "request_id": "one-tone", "sample_id": "low-tone"}
            token = self.tokens["sender"]
            for invalid in (sample | {"sample_id": "unknown"}, sample | {"samples": [128]}, sample | {"text": "mix"}):
                self.assertEqual(
                    self.call("POST", path, token, invalid, status=400), {"error": "invalid_friend_message"}
                )
            self.assertEqual(
                self.call("POST", path, token, sample | {"recipient_id": outsider["id"]}, status=403),
                {"error": "friend_message_unavailable"},
            )
            sent = self.call("POST", path, token, sample)
            self.assertEqual(self.call("POST", path, token, sample), sent)
            self.assertEqual(
                self.call("POST", path, token, sample | {"sample_id": "high-tone"}, status=409),
                {"error": "request_id_reused"},
            )
            high = self.call("POST", path, token, sample | {"sample_id": "high-tone", "request_id": "second-tone"})

        with self.serve():
            for account, role in (("recipient", alternate), ("outsider", outsider)):
                self.enter(account, role)
                self.assertEqual(self.call("GET", path, self.tokens[account]), {"messages": []})
            self.enter("recipient", recipient)
            old, audio, second_audio = self.call("GET", path, self.tokens["recipient"])["messages"]
            self.assertEqual(old, {"id": legacy["id"], "author": sender, "text": "Ready"})
            waveform = [112] * 8 + [144] * 8
            self.assertEqual(
                audio,
                {
                    "id": sent["id"],
                    "author": sender,
                    "audio": {"sample_id": "low-tone", "sample_rate_hz": 8_000, "samples": waveform * 40},
                },
            )
            self.assertEqual(
                second_audio,
                {
                    "id": high["id"],
                    "author": sender,
                    "audio": {
                        "sample_id": "high-tone",
                        "sample_rate_hz": 8_000,
                        "samples": ([112] * 4 + [144] * 4) * 80,
                    },
                },
            )
            self.enter("sender", sender)
            self.act("recipient", "block", sender["id"])
            self.assertEqual(self.call("GET", path, self.tokens["recipient"]), {"messages": []})
            self.assertEqual(self.call("POST", path, self.tokens["sender"], sample), sent)
            self.assertEqual(
                self.call("POST", path, self.tokens["sender"], sample | {"request_id": "blocked"}, status=403),
                {"error": "friend_message_unavailable"},
            )

    def test_inbox_delivers_a_bounded_pcm_clip_once_to_its_recipient(self):
        """Recover one second of synthetic audio after a restart without duplicating it."""
        path = "/world/friends/inbox"
        pcm = bytes([112] * 8 + [144] * 8) * 500
        encoded = b64encode(pcm).decode("ascii")
        with self.serve():
            sender, recipient, outsider = (self.enter(account) for account in ACCOUNTS)
            self.act("sender", "invite", recipient["id"])
            self.act("recipient", "accept", sender["id"])
            token = self.tokens["sender"]
            clip = {"recipient_id": recipient["id"], "request_id": "clip", "pcm_u8": encoded}
            for invalid in (None, [], "", "?", "AB==", "AA==\n", b64encode(pcm + b"x").decode("ascii")):
                with self.subTest(length=len(str(invalid))):
                    self.assertEqual(
                        self.call("POST", path, token, clip | {"pcm_u8": invalid}, status=400),
                        {"error": "invalid_friend_message"},
                    )
            self.call("POST", path, token, clip | {"text": "mixed"}, status=400)
            self.call("POST", path, token, clip | {"samples": [1]}, status=400)
            self.call("POST", path, token, clip | {"pcm_u8": "A" * 12288}, status=413)
            self.call("POST", path, token, clip | {"recipient_id": outsider["id"]}, status=403)
            receipt = self.call("POST", path, token, clip)
            for changed in (
                clip | {"pcm_u8": "AA=="},
                clip | {"pcm_u8": encoded[4:]},
                {"recipient_id": recipient["id"], "request_id": "clip", "sample_id": "low-tone"},
            ):
                self.call("POST", path, token, changed, status=409)

        with self.serve():
            for account, role in zip(ACCOUNTS, (sender, recipient, outsider), strict=True):
                self.enter(account, role)
            self.assertEqual(self.call("POST", path, self.tokens["sender"], clip), receipt)
            self.assertEqual(self.call("GET", path, self.tokens["outsider"]), {"messages": []})
            (message,) = self.call("GET", path, self.tokens["recipient"])["messages"]
            audio = {"sample_rate_hz": 8_000, "pcm_u8": encoded}
            self.assertEqual(message, receipt | {"author": sender, "audio": audio})
            self.act("recipient", "block", sender["id"])
            self.assertEqual(self.call("GET", path, self.tokens["recipient"]), {"messages": []})
            self.call("POST", path, self.tokens["sender"], clip | {"request_id": "again"}, status=403)

    @unittest.skipUnless(which("arecord") and which("aplay"), "requires ALSA utilities")
    def test_inbox_records_and_plays_a_clip_on_virtual_devices(self):
        """Route two tones through file-only ALSA devices and a restarted inbox."""
        path = "/world/friends/inbox"
        root = self.database.parent
        config = root / "audio.conf"
        config.write_text(
            "pcm.silence { type null }\n"
            'pcm.source { type file slave.pcm "silence" file "/dev/null" infile "tone.raw" format "raw" }\n'
            'pcm.sink { type file slave.pcm "silence" file "played.raw" format "raw" }\n',
            encoding="ascii",
        )
        expected = bytes([112] * 8 + [144] * 8) * 250 + bytes([112] * 4 + [144] * 4) * 500
        (root / "tone.raw").write_bytes(expected)
        options = {"env": dict(os.environ, ALSA_CONFIG_PATH=str(config)), "cwd": root, "check": True, "timeout": 5}
        fmt = ["-q", "-t", "raw", "-c", "1", "-f", "U8", "-r", "8000"]
        clip = subprocess.run(["arecord", "-D", "source", *fmt, "-d", "1"], capture_output=True, **options)
        self.assertEqual(clip.stdout, expected)
        with self.serve():
            sender, recipient = self.enter("sender"), self.enter("recipient")
            self.act("sender", "invite", recipient["id"])
            self.act("recipient", "accept", sender["id"])
            self.call(
                "POST",
                path,
                self.tokens["sender"],
                {
                    "request_id": "record",
                    "recipient_id": recipient["id"],
                    "pcm_u8": b64encode(clip.stdout).decode(),
                },
            )
        with self.serve():
            self.enter("recipient", recipient)
            (message,) = self.call("GET", path, self.tokens["recipient"])["messages"]
            pcm = b64decode(message["audio"]["pcm_u8"], validate=True)
            self.assertEqual(message["audio"]["sample_rate_hz"], 8000)
            subprocess.run(["aplay", "-D", "sink", *fmt], input=pcm, **options)
        played = (root / "played.raw").read_bytes()
        self.assertEqual(played[: len(expected)], expected)
        self.assertLessEqual(set(played[len(expected) :]), {128})

    def test_friend_message_retry_recovers_only_the_senders_receipt_after_block(self):
        """Recover a committed receipt without delivering a new blocked message."""
        path = "/world/friends/inbox"
        unavailable = {"error": "friend_message_unavailable"}
        empty = {"messages": []}
        with self.serve():
            sender, recipient = (self.enter(account) for account in ("sender", "recipient"))
            alternate = self.call("POST", "/characters", self.tokens["sender"], {"name": "Recorder"}, status=201)
            body = {"recipient_id": recipient["id"], "text": "Meet at noon", "request_id": "meeting"}
            self.assertEqual(
                self.call("POST", path, self.tokens["sender"], body | {"recipient_id": 6000}, status=403), unavailable
            )
            self.act("sender", "invite", recipient["id"])
            self.act("recipient", "accept", sender["id"])
            receipt = self.call("POST", path, self.tokens["sender"], body)
            self.act("recipient", "block", sender["id"])

        with self.serve():
            self.enter("sender", sender)
            self.enter("recipient", recipient)
            self.assertEqual(self.call("GET", path, self.tokens["recipient"]), empty)
            self.assertEqual(self.call("POST", path, self.tokens["sender"], body), receipt)
            self.assertEqual(
                self.call("POST", path, self.tokens["sender"], body | {"text": "Meet at dusk"}, status=409),
                {"error": "request_id_reused"},
            )
            self.assertEqual(
                self.call("POST", path, self.tokens["sender"], body | {"request_id": "new"}, status=403), unavailable
            )
            self.enter("sender", alternate)
            self.enter("outsider")
            for account in ("sender", "outsider"):
                with self.subTest(account=account):
                    self.assertEqual(self.call("POST", path, self.tokens[account], body, status=403), unavailable)
                    self.assertEqual(self.call("GET", path, self.tokens[account]), empty)
            self.assertEqual(self.call("GET", path, self.tokens["recipient"]), empty)
            self.act("recipient", "unblock", sender["id"])
            self.assertEqual(
                self.call("GET", path, self.tokens["recipient"]),
                {"messages": [{"id": receipt["id"], "author": sender, "text": body["text"]}]},
            )
            self.act("recipient", "remove", sender["id"])
            self.enter("sender", sender)
            self.assertEqual(self.call("POST", path, self.tokens["sender"], body), receipt)
            self.assertEqual(
                self.call("POST", path, self.tokens["sender"], body | {"request_id": "new"}, status=403), unavailable
            )

    def partner(self, account, action=None, target=None, *, status=200):
        """Read or act on a partnership using the account's selected role."""
        method = "GET" if action is None else "POST"
        body = None if action is None else {"action": action, "target": target}
        return self.call(method, "/world/partner", self.tokens.get(account), body, status=status)

    def appointment(self, account, body=None, *, status=200):
        """Read or act on the appointment as the selected local role."""
        response = self.call(
            "GET" if body is None else "POST", APPOINTMENT_ROUTE, self.tokens.get(account), body, status=status
        )
        return response["slot"] if status == 200 else response

    def test_partnership_appointment_access_uses_saved_bounds_and_exact_guest_after_restart(self):
        empty = {"error": "accepted_partnership_required"}
        with self.serve(appointment=APPOINTMENT_SLOT):
            self.appointment("anonymous", status=401)
            self.appointment("sender", status=409)
            sender, recipient, guest = (self.enter(account) for account in ACCOUNTS)
            alternate = self.call("POST", "/characters", self.tokens["outsider"], {"name": "Scout"}, status=201)
            proposal = self.partner("sender", "propose", recipient["id"])["outgoing"][0]
            reserve = {"action": "reserve", "guest_id": guest["id"], "request_id": "book"}
            self.assertEqual(self.appointment("sender", reserve, status=403), empty)
            self.partner("recipient", "accept", proposal["id"])
            self.assertEqual(
                self.appointment("recipient"),
                {
                    **APPOINTMENT_SLOT,
                    "reservation_id": None,
                    "guest_id": None,
                    "can_enter": False,
                },
            )
            reserved = self.appointment("sender", reserve)
            self.assertEqual(
                reserved,
                {
                    **APPOINTMENT_SLOT,
                    "reservation_id": reserved["reservation_id"],
                    "guest_id": guest["id"],
                    "can_enter": False,
                },
            )
            self.assertGreater(reserved["reservation_id"], 0)
            self.assertEqual(self.appointment("recipient"), reserved)
            self.assertEqual(self.appointment("outsider"), reserved)
            self.enter("outsider", alternate)
            self.assertIsNone(self.appointment("outsider"))

        moved_slot = {"starts_at": 1_050, "ends_at": 1_060}
        with self.serve(appointment=moved_slot):
            for account, role in zip(ACCOUNTS, (sender, recipient, guest)):
                self.enter(account, role)
            self.now = 1_019.99
            self.assertEqual(self.appointment("outsider"), reserved)
            self.assertEqual(self.appointment("recipient", reserve), reserved)
            moved_reserve = reserve | {"guest_id": alternate["id"], "request_id": "book-moved"}
            self.assertEqual(
                self.appointment("recipient", moved_reserve, status=409), {"error": "appointment_unavailable"}
            )
            self.now = 1_020
            for account in ACCOUNTS:
                self.assertEqual(self.appointment(account), reserved | {"can_enter": True})
            self.enter("outsider", alternate)
            self.assertIsNone(self.appointment("outsider"))
            self.enter("outsider", guest)
            self.now = 1_040
            self.assertIsNone(self.appointment("outsider"))
            self.assertEqual(
                self.appointment("recipient"),
                {
                    **moved_slot,
                    "reservation_id": None,
                    "guest_id": None,
                    "can_enter": False,
                },
            )
            replacement = self.appointment("recipient", moved_reserve)
            self.assertGreater(replacement["reservation_id"], reserved["reservation_id"])
            self.assertIsNone(self.appointment("outsider"))
            self.enter("outsider", alternate)
            self.assertEqual(self.appointment("outsider"), replacement)

    def test_partnership_appointment_serializes_competing_reservations_and_retries(self):
        accounts = ACCOUNTS | {
            "rival": "rival-key-for-appointment-tests-only",
            "guest": "guest-key-for-appointment-tests-only",
        }
        with self.serve(appointment=APPOINTMENT_SLOT, accounts=accounts):
            sender, recipient, outsider, rival, guest = (self.enter(account) for account in accounts)
            first = self.partner("sender", "propose", recipient["id"])["outgoing"][0]
            self.partner("recipient", "accept", first["id"])
            second = self.partner("outsider", "propose", rival["id"])["outgoing"][0]
            self.partner("rival", "accept", second["id"])
            reserve = {"action": "reserve", "guest_id": guest["id"], "request_id": "book"}
            attempts = together(
                lambda: request(self.port, "POST", APPOINTMENT_ROUTE, self.tokens["sender"], reserve),
                lambda: request(self.port, "POST", APPOINTMENT_ROUTE, self.tokens["outsider"], reserve),
            )
            self.assertCountEqual([status for status, _ in attempts], [200, 409])
            winner, other_partner, loser = (
                ("sender", "recipient", "outsider") if attempts[0][0] == 200 else ("outsider", "rival", "sender")
            )
            self.assertIsNone(self.appointment(loser))
            reserved = self.appointment(winner)
            self.assertEqual(self.appointment(other_partner, reserve), reserved)
            other_role = outsider if loser == "outsider" else sender
            self.assertEqual(
                self.appointment(
                    winner, reserve | {"guest_id": other_role["id"], "request_id": "book-other"}, status=409
                ),
                {"error": "appointment_unavailable"},
            )
            self.assertEqual(self.appointment("guest"), reserved)

    def test_partnership_appointment_cancellation_revokes_guest_access_and_rejects_stale_id(self):
        with self.serve(appointment=APPOINTMENT_SLOT):
            sender, recipient, guest = (self.enter(account) for account in ACCOUNTS)
            proposal = self.partner("sender", "propose", recipient["id"])["outgoing"][0]
            self.partner("recipient", "accept", proposal["id"])
            reserve = {"action": "reserve", "guest_id": guest["id"], "request_id": "book"}
            first = self.appointment("sender", reserve)
            cancel = {"action": "cancel", "reservation_id": first["reservation_id"]}
            self.appointment("outsider", cancel, status=404)
            self.assertIsNone(self.appointment("recipient", cancel)["reservation_id"])
            self.assertIsNone(self.appointment("outsider"))
            second = self.appointment("recipient", reserve | {"request_id": "book-again"})
            self.assertNotEqual(second["reservation_id"], first["reservation_id"])
            self.appointment("sender", cancel, status=404)
            self.assertEqual(self.appointment("outsider"), second)
            self.now = 1_025
            self.assertTrue(self.appointment("outsider")["can_enter"])
            self.assertIsNone(self.appointment("sender", cancel | {"reservation_id": second["reservation_id"]}))
            self.assertIsNone(self.appointment("outsider"))

        with self.serve(appointment=APPOINTMENT_SLOT):
            self.enter("outsider", guest)
            self.assertIsNone(self.appointment("outsider"))

    def test_cancelled_appointment_replays_its_receipt_without_restoring_guest_access(self):
        with self.serve(appointment=APPOINTMENT_SLOT):
            sender, recipient, guest = (self.enter(account) for account in ACCOUNTS)
            alternative = self.call("POST", "/characters", self.tokens["outsider"], {"name": "Scout"}, status=201)
            proposal = self.partner("sender", "propose", recipient["id"])["outgoing"][0]
            self.partner("recipient", "accept", proposal["id"])
            reserve = {"action": "reserve", "guest_id": guest["id"], "request_id": "book-first"}
            first = self.appointment("sender", reserve)
            self.assertEqual(
                self.appointment("recipient", reserve | {"guest_id": alternative["id"]}, status=409),
                {"error": "appointment_unavailable"},
            )
            self.assertEqual(self.appointment("recipient", reserve), first)
            cancel = {"action": "cancel", "reservation_id": first["reservation_id"]}
            self.appointment("recipient", cancel)
            self.assertIsNone(self.appointment("outsider"))

        with self.serve(appointment=APPOINTMENT_SLOT):
            for account, role in zip(ACCOUNTS, (sender, recipient, guest)):
                self.enter(account, role)
            for account in ("sender", "recipient"):
                self.assertEqual(self.appointment(account, reserve), first)
                self.assertEqual(
                    self.appointment(account, reserve | {"guest_id": alternative["id"]}, status=409),
                    {"error": "request_id_reused"},
                )
            self.assertIsNone(self.appointment("sender")["reservation_id"])
            self.assertIsNone(self.appointment("outsider"))
            replacement = self.appointment("sender", reserve | {"request_id": "book-again"})
            self.assertGreater(replacement["reservation_id"], first["reservation_id"])
            self.assertEqual(self.appointment("sender", reserve), first)
            self.appointment("recipient", cancel, status=404)
            self.assertEqual(self.appointment("outsider"), replacement)

    def test_partnership_appointment_rejects_invalid_guest_and_booking_at_start(self):
        with self.serve(appointment=APPOINTMENT_SLOT):
            sender, recipient, guest = (self.enter(account) for account in ACCOUNTS)
            proposal = self.partner("sender", "propose", recipient["id"])["outgoing"][0]
            self.partner("recipient", "accept", proposal["id"])

            for target, status in ((True, 400), (sender["id"], 400), (recipient["id"], 400), (2**62, 404)):
                with self.subTest(target=target):
                    self.appointment(
                        "sender", {"action": "reserve", "guest_id": target, "request_id": "book"}, status=status
                    )
            self.assertIsNone(self.appointment("sender")["reservation_id"])

            self.now = 1_020
            self.appointment("sender", {"action": "reserve", "guest_id": guest["id"], "request_id": "book"}, status=409)
            self.assertIsNone(self.appointment("sender"))

    def test_partnership_appointment_loses_guest_access_when_partnership_ends(self):
        with self.serve(appointment=APPOINTMENT_SLOT):
            sender, recipient, guest = (self.enter(account) for account in ACCOUNTS)
            proposal = self.partner("sender", "propose", recipient["id"])["outgoing"][0]
            self.partner("recipient", "accept", proposal["id"])
            self.appointment("sender", {"action": "reserve", "guest_id": guest["id"], "request_id": "book"})
            self.now = 1_020
            self.assertTrue(self.appointment("outsider")["can_enter"])
            self.partner("recipient", "end", proposal["id"])
            self.assertIsNone(self.appointment("outsider"))

    def test_partnership_appointment_validates_authored_bounds_before_starting(self):
        for slot in (
            {"starts_at": 1_040, "ends_at": 1_040},
            {"starts_at": False, "ends_at": 1_040},
            {"starts_at": -1, "ends_at": 1_040},
            {"starts_at": 1_020, "ends_at": 2**53},
            {"starts_at": 1_020},
            ["1020", "1040"],
        ):
            with self.subTest(slot=slot), self.assertRaisesRegex(ValueError, "Invalid partnership appointment"):
                with LocalWorldServer(self.database, port=0, accounts=ACCOUNTS, partnership_appointment=slot):
                    pass
        self.assertFalse(self.database.exists())

    def test_partnership_appointment_disabled_without_authored_slot(self):
        with self.serve():
            self.enter("sender")
            self.appointment("sender", status=404)

    def test_partnership_requires_consent_and_survives_restarts_until_either_role_ends_it(self):
        """Only the invited role may accept, and an ended proposal cannot be replayed."""
        empty = {"partner": None, "incoming": [], "outgoing": []}
        with self.serve():
            self.partner("anonymous", status=401)
            self.partner("sender", status=409)
            sender, recipient, outsider = (self.enter(account) for account in ACCOUNTS)
            self.act("sender", "invite", recipient["id"])
            self.act("recipient", "accept", sender["id"])
            alternate = self.call("POST", "/characters", self.tokens["sender"], {"name": "Scout"}, status=201)
            self.partner("sender", "propose", alternate["id"], status=404)
            cancelled = self.partner("sender", "propose", recipient["id"])["outgoing"][0]
            self.partner("recipient", "cancel", cancelled["id"], status=404)
            self.assertEqual(self.partner("sender", "cancel", cancelled["id"]), empty)
            declined = self.partner("sender", "propose", recipient["id"])["outgoing"][0]
            self.assertEqual(self.partner("recipient", "decline", declined["id"]), empty)
            offer = self.partner("sender", "propose", recipient["id"])["outgoing"][0]
            self.assertNotEqual(offer["id"], declined["id"])
            self.partner("sender", "accept", offer["id"], status=404)
            self.partner("outsider", "accept", offer["id"], status=404)
            self.assertEqual(self.partner("outsider"), empty)

        with self.serve():
            self.enter("sender", sender)
            self.enter("recipient", recipient)
            self.assertEqual(self.partner("recipient")["incoming"], [{"id": offer["id"], "role": sender}])
            self.assertEqual(
                self.partner("recipient", "accept", offer["id"]),
                {**empty, "partner": {"id": offer["id"], "role": sender}},
            )

        with self.serve():
            self.enter("sender", sender)
            self.enter("recipient", recipient)
            self.assertEqual(self.partner("sender")["partner"], {"id": offer["id"], "role": recipient})
            self.assertEqual(self.partner("sender", "end", offer["id"]), empty)
            self.assertEqual(self.partner("recipient"), empty)
            self.assertEqual(self.friends("sender")["friends"], [recipient])
            renewed = self.partner("recipient", "propose", sender["id"])["outgoing"][0]
            self.partner("sender", "end", offer["id"], status=404)
            self.assertEqual(self.partner("sender")["incoming"], [{"id": renewed["id"], "role": recipient}])

    def test_partnership_accepts_only_one_of_two_concurrent_matches(self):
        """Exclusive partnerships settle only one acceptance in competing requests."""
        with self.serve():
            sender, recipient, outsider = (self.enter(account) for account in ACCOUNTS)
            first = self.partner("sender", "propose", recipient["id"])["outgoing"][0]
            second = self.partner("sender", "propose", outsider["id"])["outgoing"][-1]
            attempts = together(
                lambda: request(
                    self.port,
                    "POST",
                    "/world/partner",
                    self.tokens["recipient"],
                    {"action": "accept", "target": first["id"]},
                ),
                lambda: request(
                    self.port,
                    "POST",
                    "/world/partner",
                    self.tokens["outsider"],
                    {"action": "accept", "target": second["id"]},
                ),
            )
            self.assertCountEqual([status for status, _ in attempts], [200, 404])
            partner = self.partner("sender")["partner"]
            winner = recipient if attempts[0][0] == 200 else outsider
            self.assertEqual(partner["role"], winner)
            self.assertEqual(self.partner("sender")["outgoing"], [])

    def test_partnership_expiry_survives_restart_and_allows_renewal(self):
        """Freeze the original deadline and allow fresh consent after it."""
        empty = {"partner": None, "incoming": [], "outgoing": []}
        missing = {"error": "partnership_not_found"}
        self.now = 1_000.75
        with self.serve(proposal_seconds=10):
            sender, recipient, outsider = (self.enter(account) for account in ACCOUNTS)
            alternate_sender = self.call("POST", "/characters", self.tokens["sender"], {"name": "Scout"}, status=201)
            alternate_recipient = self.call(
                "POST", "/characters", self.tokens["recipient"], {"name": "Guide"}, status=201
            )
            offer = self.partner("sender", "propose", recipient["id"])["outgoing"][0]
            self.now = 1_010.25
            error = self.partner("recipient", "propose", sender["id"], status=409)
            self.assertEqual(error, {"error": "partnership_proposal_exists"})
            for account, role in (
                ("sender", alternate_sender),
                ("recipient", alternate_recipient),
                ("outsider", outsider),
            ):
                with self.subTest(account=account):
                    self.enter(account, role)
                    self.assertEqual(self.partner(account), empty)
                    self.assertEqual(self.partner(account, "accept", offer["id"], status=404), missing)
            self.enter("sender", sender)
            self.enter("recipient", recipient)
            self.assertEqual(self.partner("sender")["outgoing"], [offer])
            self.assertEqual(self.partner("recipient")["incoming"], [{"id": offer["id"], "role": sender}])

        self.now = 1_010.75
        with self.serve(proposal_seconds=30):
            self.enter("sender", sender)
            self.enter("recipient", recipient)
            self.assertEqual(self.partner("recipient", "accept", offer["id"], status=404), missing)
            self.assertEqual(self.partner("recipient", "decline", offer["id"], status=404), missing)
            self.assertEqual(self.partner("sender", "cancel", offer["id"], status=404), missing)
            self.assertEqual(self.partner("sender"), empty)
            self.assertEqual(self.partner("recipient"), empty)
            renewed = self.partner("recipient", "propose", sender["id"])["outgoing"][0]
            self.assertNotEqual(renewed["id"], offer["id"])
            self.assertEqual(self.partner("recipient", "accept", offer["id"], status=404), missing)
            self.assertEqual(self.partner("sender")["incoming"], [{"id": renewed["id"], "role": recipient}])
            self.now = 1_039
            self.assertEqual(
                self.partner("sender", "accept", renewed["id"])["partner"], {"id": renewed["id"], "role": recipient}
            )

    def test_partnership_accepted_before_expiry_survives_and_removes_competition(self):
        """Accept before the deadline and require new consent for competing offers."""
        empty = {"partner": None, "incoming": [], "outgoing": []}
        with self.serve(proposal_seconds=10):
            sender, recipient, outsider = (self.enter(account) for account in ACCOUNTS)
            accepted = self.partner("sender", "propose", recipient["id"])["outgoing"][0]
            self.now = 1_005
            competing = self.partner("outsider", "propose", sender["id"])["outgoing"][0]
            self.now = 1_009
            self.assertEqual(
                self.partner("recipient", "accept", accepted["id"])["partner"], {"id": accepted["id"], "role": sender}
            )
            self.assertEqual(self.partner("outsider"), empty)
            self.assertEqual(
                self.partner("sender", "accept", competing["id"], status=404), {"error": "partnership_not_found"}
            )
        self.now = 1_030
        with self.serve():
            for account, role in zip(ACCOUNTS, (sender, recipient, outsider)):
                self.enter(account, role)
            self.assertEqual(self.partner("sender")["partner"], accepted)
            self.assertEqual(self.partner("recipient", "end", accepted["id"]), empty)
            renewed = self.partner("outsider", "propose", sender["id"])["outgoing"][0]
            self.assertNotEqual(renewed["id"], competing["id"])
            self.assertEqual(
                self.partner("sender", "accept", renewed["id"])["partner"], {"id": renewed["id"], "role": outsider}
            )

    def test_partnership_preserves_legacy_pending_and_accepted_rows(self):
        """Load a legacy schema without expiring pending or accepted rows."""
        with self.serve():
            sender, recipient, outsider = (self.enter(account) for account in ACCOUNTS)
            alternate = self.call("POST", "/characters", self.tokens["recipient"], {"name": "Guide"}, status=201)
            accepted = self.partner("sender", "propose", recipient["id"])["outgoing"][0]
            self.partner("recipient", "accept", accepted["id"])
            pending = self.partner("outsider", "propose", alternate["id"])["outgoing"][0]
        with closing(connect(self.database)) as database, database:
            columns = {row[1] for row in database.execute("PRAGMA table_info(local_partnerships)")}
            if "expires_at" in columns:
                database.execute("ALTER TABLE local_partnerships DROP COLUMN expires_at")

        self.now = 10_000
        with self.serve(proposal_seconds=10):
            self.enter("sender", sender)
            self.assertEqual(self.partner("sender")["partner"], accepted)
            self.enter("recipient", alternate)
            self.assertEqual(self.partner("recipient")["incoming"], [{"id": pending["id"], "role": outsider}])
            self.assertEqual(
                self.partner("recipient", "accept", pending["id"])["partner"], {"id": pending["id"], "role": outsider}
            )

    def test_presence_includes_only_accepted_friends_with_their_role_selected(self):
        """Track the active role through invitations, selection, logout and restart."""
        path = "/world/friends/presence"
        empty = {"online": []}
        with self.serve():
            self.assertEqual(self.call("GET", path, status=401), {"error": "session_required"})
            self.assertEqual(self.call("GET", path, self.tokens["sender"], status=409), {"error": "enter_world_first"})
            sender, recipient, outsider = (self.enter(account) for account in ACCOUNTS)
            alternate = self.call("POST", "/characters", self.tokens["sender"], {"name": "Scout"}, status=201)
            self.act("sender", "invite", recipient["id"])
            for name in ACCOUNTS:
                self.assertEqual(self.call("GET", path, self.tokens[name]), empty)

            self.act("recipient", "accept", sender["id"])
            views = together(
                lambda: request(self.port, "GET", path, self.tokens["sender"]),
                lambda: request(self.port, "GET", path, self.tokens["recipient"]),
            )
            self.assertEqual(views, ((200, {"online": [recipient]}), (200, {"online": [sender]})))
            self.assertEqual(self.call("GET", path, self.tokens["outsider"]), empty)

            self.enter("sender", alternate)
            self.assertEqual(self.call("GET", path, self.tokens["recipient"]), empty)
            self.assertEqual(self.call("GET", path, self.tokens["sender"]), empty)
            self.enter("sender", sender)
            self.assertEqual(self.call("GET", path, self.tokens["recipient"]), {"online": [sender]})
            self.call("DELETE", "/session", self.tokens["recipient"])
            self.assertEqual(self.call("GET", path, self.tokens["sender"]), empty)
            self.assertEqual(
                self.call("GET", path, self.tokens["recipient"], status=401), {"error": "session_required"}
            )

        with self.serve():
            self.enter("sender", sender)
            self.enter("outsider", outsider)
            self.assertEqual(self.call("GET", path, self.tokens["sender"]), empty)
            self.enter("recipient", recipient)
            self.assertEqual(self.call("GET", path, self.tokens["sender"]), {"online": [recipient]})
            self.act("recipient", "remove", sender["id"])
            self.assertEqual(self.call("GET", path, self.tokens["sender"]), empty)
            self.assertEqual(self.call("GET", path, self.tokens["recipient"]), empty)

    def test_requires_recipient_acceptance_and_persists_friendship_until_removal(self):
        """Keep invitations private and preserve only authorized relationship changes."""
        empty = {"friends": [], "incoming": [], "outgoing": [], "blocked": []}
        with self.serve():
            self.assertEqual(self.call("GET", ROUTE, status=401), {"error": "session_required"})
            self.assertEqual(self.call("GET", ROUTE, self.tokens["sender"], status=409), {"error": "enter_world_first"})
            sender, recipient, outsider = (self.enter(account) for account in ACCOUNTS)
            alternate = self.call("POST", "/characters", self.tokens["sender"], {"name": "Scout"}, status=201)
            self.assertEqual(
                self.act("sender", "unknown", recipient["id"], status=400), {"error": "invalid_friend_action"}
            )
            for target in (False, 0, sender["id"], 2**63):
                with self.subTest(target=target):
                    self.assertEqual(
                        self.act("sender", "invite", target, status=400), {"error": "invalid_friend_target"}
                    )
            for target in (alternate["id"], 6000):
                with self.subTest(target=target):
                    self.assertEqual(self.act("sender", "invite", target, status=404), {"error": "character_not_found"})

            pending_out = {**empty, "outgoing": [recipient]}
            pending_in = {**empty, "incoming": [sender]}
            self.assertEqual(self.act("sender", "invite", recipient["id"]), pending_out)
            self.assertEqual(self.friends("recipient"), pending_in)
            self.assertEqual(self.act("sender", "invite", recipient["id"], status=409), {"error": "friendship_exists"})
            self.assertEqual(self.act("recipient", "invite", sender["id"], status=409), {"error": "friendship_exists"})
            self.assertEqual(
                self.act("sender", "accept", recipient["id"], status=404), {"error": "friendship_not_found"}
            )
            for action in ("accept", "remove"):
                self.assertEqual(
                    self.act("outsider", action, sender["id"], status=404), {"error": "friendship_not_found"}
                )
            self.assertEqual(self.friends("sender"), pending_out)
            self.assertEqual(self.friends("recipient"), pending_in)
            self.assertEqual(self.friends("outsider"), empty)
            self.enter("sender", alternate)
            self.assertEqual(self.friends("sender"), empty)

        with self.serve():
            self.enter("sender", sender)
            self.enter("recipient", recipient)
            self.enter("outsider", outsider)
            self.assertEqual(self.friends("recipient"), pending_in)
            self.assertEqual(self.act("recipient", "accept", sender["id"]), {**empty, "friends": [sender]})
            self.assertEqual(self.friends("sender"), {**empty, "friends": [recipient]})
            self.assertEqual(self.friends("outsider"), empty)

        with self.serve():
            self.enter("sender", sender)
            self.enter("recipient", recipient)
            self.enter("outsider", outsider)
            self.assertEqual(
                self.act("outsider", "remove", sender["id"], status=404), {"error": "friendship_not_found"}
            )
            self.assertEqual(self.friends("recipient"), {**empty, "friends": [sender]})
            self.assertEqual(self.friends("sender"), {**empty, "friends": [recipient]})
            self.assertEqual(self.act("recipient", "remove", sender["id"]), empty)
            self.assertEqual(self.friends("sender"), empty)

    def test_concurrent_reciprocal_invitations_leave_one_pending_relationship(self):
        """Keep one invite when both characters request friendship at once."""
        with self.serve():
            sender = self.enter("sender")
            recipient = self.enter("recipient")
            responses = together(
                lambda: request(
                    self.port, "POST", ROUTE, self.tokens["sender"], {"action": "invite", "target": recipient["id"]}
                ),
                lambda: request(
                    self.port, "POST", ROUTE, self.tokens["recipient"], {"action": "invite", "target": sender["id"]}
                ),
            )
            self.assertEqual(sorted(status for status, _ in responses), [200, 409])
            if responses[0][0] == 200:
                inviter, invited = "sender", "recipient"
                inviter_role, invited_role = sender, recipient
            else:
                inviter, invited = "recipient", "sender"
                inviter_role, invited_role = recipient, sender
            empty = {"friends": [], "incoming": [], "outgoing": [], "blocked": []}
            self.assertEqual(self.friends(inviter), {**empty, "outgoing": [invited_role]})
            self.assertEqual(self.friends(invited), {**empty, "incoming": [inviter_role]})
            self.assertEqual(self.act(inviter, "remove", invited_role["id"]), empty)
            self.assertEqual(self.friends(invited), empty)
