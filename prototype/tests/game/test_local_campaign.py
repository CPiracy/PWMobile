import json
import sqlite3
import unittest
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from listeners import running_listeners
from test_local_accounts import together
from test_local_world import TEST_KEY, request

from pwm.api.local_world import LocalWorldServer
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_inventory import add_items
from pwm.game.local_campaign import CONTENT


class CampaignTest(unittest.TestCase):
    endpoint_port = 0

    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.database = directory / "campaign.sqlite3"
        self.now = 2_000
        self.sequence = 0

    @contextmanager
    def serve(self, **options):
        """Start the campaign service with a controlled clock.

        Args:
            **options: World configuration overrides.

        Yields:
            The live HTTP server.
        """
        with LocalWorldServer(self.database, TEST_KEY, port=self.endpoint_port, **options) as server:
            server.clock = lambda: self.now
            self.port = server.server_port
            with running_listeners(server):
                status, manifest = request(self.port, "GET", "/bootstrap")
                self.assertEqual(status, 200)
                self.revision = manifest["resource_revision"]
                status, session = request(self.port, "POST", "/session", TEST_KEY)
                self.assertEqual(status, 201)
                self.token = session["token"]
                yield server

    def create(self, name):
        status, character = request(self.port, "POST", "/characters", self.token, {"name": name})
        self.assertEqual(status, 201)
        return character["id"]

    def enter(self, character, locale="EN"):
        self.character = character
        status, entry = request(
            self.port,
            "POST",
            "/world/enter",
            self.token,
            {"character_id": character, "locale": locale, "resource_revision": self.revision},
        )
        self.assertEqual(status, 200, entry)
        self.assertEqual(entry["locale"], locale)
        return entry["campaign"]

    def command(self, action, target=None, *, status=200, key=None, **extra):
        self.sequence += 1
        result, response = request(
            self.port,
            "POST",
            "/world/action",
            self.token,
            {
                "character_id": self.character,
                "request_id": key if key is not None else f"step-{self.sequence}",
                "action": action,
                "target": target,
                **extra,
            },
        )
        self.assertEqual(result, status, response)
        return response["campaign"] if result == 200 else response

    def walk(self, *coordinates):
        for x in coordinates:
            self.command("move", [x, 0, 0])

    def finish_field(self):
        self.prepare_field_study()
        rewarded = self.command("turn_in", "field-study", key="field-reward")
        self.assertEqual(rewarded["quests"]["field-study"]["status"], "complete")
        self.assertEqual(rewarded["items"]["copper-tool"], 1)
        self.assertNotIn("reed", self.command("turn_in", "field-log")["items"])
        self.command("equip", "copper-tool")
        return rewarded

    def prepare_field_study(self):
        """Complete the authored Field Study goals and return to its quest giver."""
        self.command("talk", "lab-guide")
        self.command("accept", "field-study")
        self.command("accept", "field-log")
        self.command("turn_in", "field-study", status=409)
        self.walk(1, 2, 3, 4)
        self.command("travel", "field-path")
        self.walk(1)
        gathered = self.command("gather", "reed-bank", key="first-gather")
        self.assertEqual(self.command("gather", "reed-bank", key="first-gather"), gathered)
        self.command("gather", "reed-bank", status=409)
        self.walk(2)
        self.command("use_skill", "field-mote", skill="spark")
        self.command("use_skill", "field-mote", skill="spark", status=409)
        self.walk(3)
        self.command("use_skill", "field-mote", skill="strike")
        self.walk(2, 1, 0)
        self.command("travel", "entry-path")
        self.walk(3, 2)

    def reach_vault(self):
        self.command("accept", "vault-trial")
        self.walk(3, 4)
        self.command("travel", "field-path")
        self.walk(1, 2, 3, 4, 5, 6)
        return self.command("travel", "vault-gate")

    def open_note_dialogue(self):
        """Reach the independent route-note choice with the current role."""
        self.command("talk", "lab-guide")
        self.walk(1, 2, 3)
        self.command("travel", "field-path")
        self.command("talk", "trail-keeper")
        return self.command("dialogue_choose", "route")

    def test_story_prompt_resumes_with_its_deadline_and_awards_the_note_once(self):
        """Persist a selected role's response window and replay one successful receipt."""
        profile = {"command": "signal-ready", "duration_seconds": 9}
        with self.serve(story_timing=profile):
            hiker = self.create("Meadow Hiker")
            observer = self.create("Meadow Observer")
            self.enter(hiker)
            self.open_note_dialogue()
            started = self.command("dialogue_choose", "take-note", key="open-story-prompt")
            self.assertNotIn("trail-note", started["items"])
            self.assertEqual(started["dialogue"]["node"], "route")
            self.assertIn("story_prompt", started)
            prompt = started["story_prompt"]
            self.assertEqual(prompt["target"], "take-note")
            self.assertEqual(prompt["command"], "signal-ready")
            self.assertEqual(prompt["deadline"], 2_009)
            self.assertTrue(prompt["attempt_id"])
            self.assertEqual(
                self.command("dialogue_choose", "take-note", status=409),
                {"error": "story_prompt_already_pending"},
            )

            self.enter(observer)
            self.open_note_dialogue()
            self.assertNotIn("story_prompt", self.enter(observer))
            self.assertEqual(
                self.command(
                    "story_respond", {"attempt_id": prompt["attempt_id"], "command": "signal-ready"}, status=409
                ),
                {"error": "story_prompt_not_pending"},
            )

        with self.serve(story_timing={"command": "new-signal", "duration_seconds": 2}):
            self.now = 2_008
            resumed = self.enter(hiker)
            self.assertEqual(resumed["story_prompt"], prompt)
            refused = {"attempt_id": prompt["attempt_id"], "command": "Signal-ready"}
            self.assertEqual(
                self.command("story_respond", refused, status=409), {"error": "story_prompt_command_invalid"}
            )
            self.assertEqual(self.enter(hiker), resumed)
            reply = {**refused, "command": "signal-ready"}
            closed = self.command("dialogue_close")
            self.assertNotIn("story_prompt", closed)
            self.assertEqual(
                self.command("story_respond", reply, status=409),
                {"error": "story_prompt_dialogue_unavailable"},
            )
            self.command("talk", "trail-keeper")
            self.assertEqual(self.command("dialogue_choose", "route")["story_prompt"], prompt)
            rewarded = self.command("story_respond", reply, key="signal-story")
            self.assertEqual(rewarded["items"]["trail-note"], 1)
            self.assertNotIn("dialogue", rewarded)
            self.assertNotIn("story_prompt", rewarded)

        with self.serve(story_timing=profile):
            self.now = 2_100
            self.assertEqual(self.enter(hiker), rewarded)
            self.assertEqual(self.command("story_respond", reply, key="signal-story"), rewarded)
            self.assertEqual(
                self.command("story_respond", refused, key="signal-story", status=409),
                {"error": "request_id_reused"},
            )
            self.assertEqual(
                self.command("story_respond", reply, status=409),
                {"error": "story_prompt_not_pending"},
            )
            self.assertEqual(self.enter(hiker), rewarded)
            self.command("talk", "trail-keeper")
            reopened = self.command("dialogue_choose", "route")
            self.assertEqual([choice["id"] for choice in reopened["dialogue"]["choices"]], ["leave"])
            self.assertEqual(reopened["items"]["trail-note"], 1)

    def test_story_skip_uses_the_saved_command_and_leaves_without_a_note(self):
        """Use the authored leave branch, consume the attempt, and replay the receipt."""
        profile = {"command": "signal-ready", "duration_seconds": 9, "skip_command": "skip-intro"}
        with self.serve(story_timing=profile):
            hiker = self.create("Skip Hiker")
            self.enter(hiker)
            self.open_note_dialogue()
            prompt = self.command("dialogue_choose", "take-note")["story_prompt"]
            self.assertEqual((prompt["skip_command"], prompt["deadline"]), ("skip-intro", 2_009))

        self.now = 2_009
        with self.serve(story_timing=profile):
            restored = self.enter(hiker)
            self.assertNotIn("story_prompt", restored)
            expired = {"attempt_id": prompt["attempt_id"], "command": "skip-intro"}
            self.assertEqual(self.command("story_respond", expired, status=409), {"error": "story_prompt_expired"})
            pending = self.command("dialogue_choose", "take-note")["story_prompt"]

        with self.serve(story_timing=profile | {"skip_command": "new-skip"}):
            self.assertEqual(self.enter(hiker)["story_prompt"], pending)
            answer = {"attempt_id": pending["attempt_id"], "command": "skip-intro"}
            self.assertEqual(
                self.command("story_respond", answer | {"command": "new-skip"}, status=409),
                {"error": "story_prompt_command_invalid"},
            )
            skipped = self.command("story_respond", answer, key="skip-story")
            self.assertNotIn("dialogue", skipped)
            self.assertNotIn("story_prompt", skipped)
            self.assertNotIn("trail-note", skipped["items"])
            self.assertEqual(
                self.command("story_respond", answer | {"command": "signal-ready"}, status=409),
                {"error": "story_prompt_not_pending"},
            )

        with self.serve():
            self.assertEqual(self.enter(hiker), skipped)
            self.assertEqual(self.command("story_respond", answer, key="skip-story"), skipped)
            self.assertEqual(self.command("story_respond", answer, status=400), {"error": "unknown_action"})

    def test_skip_and_response_settle_one_story_attempt_across_restart(self):
        """Keep exactly the winning branch when Skip coincides with completion."""
        profile = {"command": "signal-ready", "duration_seconds": 9, "skip_command": "skip-intro"}
        with self.serve(story_timing=profile):
            hiker = self.create("Story Hiker")
            self.enter(hiker)
            self.open_note_dialogue()
            prompt = self.command("dialogue_choose", "take-note")["story_prompt"]
            self.now = prompt["deadline"] - 1
            targets = [
                {"attempt_id": prompt["attempt_id"], "command": command} for command in ("signal-ready", "skip-intro")
            ]
            replies = together(
                *(
                    lambda target=target: request(
                        self.port,
                        "POST",
                        "/world/action",
                        self.token,
                        {
                            "character_id": hiker,
                            "action": "story_respond",
                            "target": target,
                            "request_id": target["command"],
                        },
                    )
                    for target in targets
                )
            )
            self.assertCountEqual([status for status, _ in replies], [200, 409])
            winner = 0 if replies[0][0] == 200 else 1
            state = replies[winner][1]["campaign"]
            self.assertEqual(state["items"].get("trail-note", 0), int(winner == 0))
            self.assertNotIn("story_prompt", state)

        self.now = prompt["deadline"] + 1
        with self.serve(story_timing=profile):
            self.assertEqual(self.enter(hiker), state)
            answer = targets[winner]
            self.assertEqual(self.command("story_respond", answer, key=answer["command"]), state)
            self.command("story_respond", targets[1 - winner], status=409)
            self.assertEqual(self.enter(hiker), state)

    def test_story_prompt_expires_at_deadline_and_rejects_the_previous_attempt(self):
        """An expired command cannot affect the next attempt or its reward."""
        profile = {"command": "mark-path", "duration_seconds": 4}
        with self.serve(story_timing=profile):
            hiker = self.create("Path Marker")
            self.enter(hiker)
            self.open_note_dialogue()
            started = self.command("dialogue_choose", "take-note", key="first-prompt")
            self.assertIn("story_prompt", started)
            old = started["story_prompt"]
            self.assertEqual((old["command"], old["deadline"]), ("mark-path", 2_004))
            late = {"attempt_id": old["attempt_id"], "command": "mark-path"}
            self.now = 2_004
            restored = self.enter(hiker)
            self.assertNotIn("story_prompt", restored)
            self.assertNotIn("trail-note", restored["items"])
            self.assertEqual(self.command("story_respond", late, status=409), {"error": "story_prompt_expired"})
            current = self.command("dialogue_choose", "take-note")["story_prompt"]
            self.assertNotEqual(current["attempt_id"], old["attempt_id"])
            self.assertEqual(current["deadline"], 2_008)
            self.assertEqual(self.command("dialogue_choose", "take-note", key="first-prompt")["story_prompt"], old)
            self.assertEqual(
                self.command("story_respond", late, status=409), {"error": "story_prompt_attempt_mismatch"}
            )
            self.assertEqual(self.enter(hiker)["story_prompt"], current)
            self.assertEqual(
                self.command("story_respond", {**late, "attempt_id": current["attempt_id"]})["items"]["trail-note"], 1
            )

    def test_story_prompt_response_rolls_back_if_its_receipt_cannot_be_saved(self):
        """Keep the original attempt available if the response transaction fails."""
        with self.serve(story_timing={"command": "stamp-route", "duration_seconds": 6}):
            hiker = self.create("Route Recorder")
            self.enter(hiker)
            self.open_note_dialogue()
            started = self.command("dialogue_choose", "take-note")
            self.assertIn("story_prompt", started)
            answer = {"attempt_id": started["story_prompt"]["attempt_id"], "command": "stamp-route"}
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("""
                    CREATE TRIGGER reject_story_receipt BEFORE INSERT ON campaign_requests
                    WHEN NEW.request_id = 'stamp-response'
                    BEGIN SELECT RAISE(ABORT, 'receipt unavailable'); END
                """)
            self.assertEqual(
                self.command("story_respond", answer, key="stamp-response", status=503),
                {"error": "storage_unavailable"},
            )
            self.assertEqual(self.enter(hiker), started)
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("DROP TRIGGER reject_story_receipt")
            recorded = self.command("story_respond", answer, key="stamp-response")
            self.assertEqual(recorded["items"]["trail-note"], 1)
            self.assertEqual(self.command("story_respond", answer, key="stamp-response"), recorded)

    def test_story_prompt_profile_rejects_invalid_options(self):
        """Refuse an invalid author profile before starting the local world."""
        for profile in (
            {},
            {"command": "signal-ready", "duration_seconds": True},
            {"command": "signal-ready", "duration_seconds": 0},
            {"command": "", "duration_seconds": 5},
            {"command": "signal-ready", "duration_seconds": 5, "extra": 1},
            {"command": "signal-ready", "duration_seconds": 5, "skip_command": "signal-ready"},
            {"command": "signal-ready", "duration_seconds": 5, "skip_command": ""},
        ):
            with self.subTest(profile=profile), self.assertRaisesRegex(ValueError, "story timing"):
                with self.serve(story_timing=profile):
                    self.fail("An invalid story timing profile started the world")

    def test_tutorial_quest_turn_in_grants_only_the_selected_item_after_restart(self):
        """Offer ready choices and persist exactly one ordinary quest turn-in."""
        quest = "trail-inventory"
        selection = {"quest": quest, "reward": "fiber"}
        key = "trail-inventory-reward"
        with self.serve():
            status, catalog = request(self.port, "GET", "/world/catalog")
            self.assertEqual(status, 200)
            self.assertNotIn("choices", catalog["quests"][quest]["reward"])
            avatar = self.create("Trail Archivist")
            self.enter(avatar)
            self.command("talk", "lab-guide")
            active = self.command("accept", quest)
            self.assertNotIn("reward_choices", active["quests"][quest])
            self.assertEqual(self.command("turn_in", selection, status=409, key=key), {"error": "quest_incomplete"})
            self.walk(1, 2, 3, 4)
            self.command("travel", "field-path")
            self.walk(1)
            collected = self.command("gather", "reed-bank")
            self.assertNotIn("reward_choices", collected["quests"][quest])
            self.walk(0)
            self.command("travel", "entry-path")
            ready = self.enter(avatar)
            self.assertEqual(ready["quests"][quest].get("reward_choices"), {"tonic": 2, "fiber": 3})

            for target, code, error in (
                (quest, 400, "quest_reward_choice_required"),
                ({"quest": quest, "reward": "copper-tool"}, 404, "quest_reward_option_not_found"),
                ({"quest": quest, "reward": 3}, 400, "invalid_target"),
            ):
                with self.subTest(target=target):
                    self.assertEqual(self.command("turn_in", target, status=code, key=key), {"error": error})
                    self.assertEqual(self.enter(avatar), ready)

            awarded = self.command("turn_in", selection, key=key)
            self.assertEqual(
                awarded["quests"][quest],
                {
                    "status": "complete",
                    "progress": [1],
                    "reward_choice": "fiber",
                },
            )
            self.assertEqual(awarded["items"], {"tonic": 1, "fiber": 3})
            self.assertEqual((awarded["xp"], awarded["coins"]), (ready["xp"] + 1, ready["coins"] + 2))

        with self.serve():
            self.assertEqual(self.enter(avatar), awarded)
            self.assertEqual(self.command("turn_in", {"reward": "fiber", "quest": quest}, key=key), awarded)
            self.assertEqual(
                self.command("turn_in", {"quest": quest, "reward": "tonic"}, key=key, status=409),
                {"error": "request_id_reused"},
            )
            self.assertEqual(self.command("turn_in", selection, status=409), {"error": "quest_not_active"})
            self.assertEqual(self.enter(avatar), awarded)
            with closing(sqlite3.connect(self.database)) as database:
                receipts = database.execute(
                    """
                    SELECT response FROM campaign_requests WHERE character_id = ? AND request_id = ?
                """,
                    (avatar, key),
                ).fetchall()
            self.assertEqual(
                [json.loads(receipt) for (receipt,) in receipts], [{"event": "turn_in", "campaign": awarded}]
            )

    def test_brace_reduces_counterattacks_until_the_saved_deadline(self):
        with self.serve():
            avatar = self.create("Brace Explorer")
            observer = self.create("Brace Observer")
            for role in (avatar, observer):
                self.enter(role)
                self.command("talk", "lab-guide")
                self.walk(1, 2, 3)
                self.command("travel", "field-path")
                self.walk(1, 2, 3)

            self.enter(avatar)
            self.assertEqual(self.command("wait")["health"], 10)
            guarded = self.command("brace", key="hold-brace")
            effect = {"id": "brace", "expires_at": self.now + 5, "remaining": 5, "damage_reduction": 1}
            self.assertEqual(guarded["energy"], 5)
            self.assertEqual(guarded["temporary_effects"], [effect])
            self.assertEqual(self.command("brace", status=409), {"error": "brace_already_active"})

            other = self.enter(observer)
            self.assertEqual(other["temporary_effects"], [])
            self.assertEqual(self.command("use_skill", "field-mote", skill="strike")["health"], 10)

        with self.serve():
            self.now += 4
            restored = self.enter(avatar)
            self.assertEqual(restored["temporary_effects"], [{**effect, "remaining": 1}])
            self.assertEqual(self.command("brace", key="hold-brace"), guarded)
            counter = self.command("use_skill", "field-mote", skill="strike")
            self.assertEqual(counter["health"], 9)
            self.assertEqual(counter["monsters"][0]["health"], 3)
            self.assertEqual(counter["energy"], 5)
            self.assertEqual(counter["temporary_effects"], restored["temporary_effects"])

            self.now = effect["expires_at"]
            self.assertEqual(self.command("brace", key="hold-brace"), guarded)
            status, state = request(self.port, "GET", "/world/state", self.token)
            self.assertEqual(status, 200, state)
            self.assertEqual(state["campaign"]["temporary_effects"], [])
            post_expiry = self.command("wait")
            self.assertEqual(post_expiry["health"], 7)
            self.assertEqual(post_expiry["energy"], 5)
            self.assertEqual(post_expiry["temporary_effects"], [])

    def test_field_monster_respawns_at_the_saved_deadline(self):
        """Restore the same target without replaying progress or another role's battle."""
        with self.serve():
            avatar = self.create("Field Explorer")
            self.enter(avatar)
            self.command("talk", "lab-guide")
            self.command("accept", "field-study")
            self.walk(1, 2, 3)
            self.command("travel", "field-path")
            self.walk(1, 2, 3)
            self.command("use_skill", "field-mote", skill="strike")
            defeated = self.command("use_skill", "field-mote", skill="strike", key="field-defeat")
            self.assertEqual(defeated["monsters"], [])
            self.assertEqual(defeated["quests"]["field-study"]["progress"], [0, 1])

            observer = self.create("Field Observer")
            self.enter(observer)
            self.walk(1, 2, 3)
            other_field = self.command("travel", "field-path")
            self.assertEqual(other_field["monsters"], [{"id": "field-mote", "position": [4, 0, 0], "health": 6}])

        with self.serve():
            self.now += 7
            self.assertEqual(self.enter(avatar), defeated)
            self.assertEqual(
                self.command("use_skill", "field-mote", skill="strike", status=404), {"error": "monster_not_found"}
            )
            self.now += 1
            status, state = request(self.port, "GET", "/world/state", self.token)
            self.assertEqual(status, 200, state)
            restored = state["campaign"]
            self.assertEqual(restored["monsters"], other_field["monsters"])
            self.assertEqual(restored["state_version"], defeated["state_version"] + 1)
            for field in ("xp", "items", "quests"):
                self.assertEqual(restored[field], defeated[field])
            self.assertEqual(self.enter(avatar), restored)
            self.assertEqual(self.command("use_skill", "field-mote", skill="strike", key="field-defeat"), defeated)
            self.assertEqual(self.enter(observer), other_field)

        with self.serve():
            self.assertEqual(self.enter(avatar), restored)
            hit = self.command("use_skill", "field-mote", skill="strike")
            self.assertEqual(hit["monsters"][0]["health"], 3)
            second = self.command("use_skill", "field-mote", skill="strike")
            self.assertEqual(second["xp"], defeated["xp"] + 3)
            self.assertEqual(second["items"]["fiber"], 2)
            self.assertEqual(second["quests"], defeated["quests"])
            self.now += 8
            hit_at_deadline = self.command("use_skill", "field-mote", skill="strike")
            self.assertEqual(hit_at_deadline["monsters"][0]["health"], 3)
            self.assertEqual(hit_at_deadline["xp"], second["xp"])

    def test_field_respawn_waits_across_travel_and_keeps_the_annex_phase(self):
        """Apply a field timer only to its own scene after leaving and returning."""
        with self.serve():
            avatar = self.create("Phase Explorer")
            self.enter(avatar)
            self.command("talk", "lab-guide")
            self.walk(1, 2, 3)
            self.command("travel", "field-path")
            self.walk(1, 2, 3)
            self.command("use_skill", "field-mote", skill="strike")
            self.command("use_skill", "field-mote", skill="strike")
            self.walk(2, 1, 0)
            self.command("travel", "entry-path")
            self.assertEqual(self.command("travel", "field-path")["monsters"], [])
            self.command("travel", "entry-path")
            self.walk(3, 2, 1, 0)
            for z in range(1, 5):
                self.command("move", [0, 0, z])
            annex = self.command("travel", "annex-gate")

        with self.serve():
            self.now += 8
            restored_annex = self.enter(avatar)
            self.assertEqual(restored_annex["monsters"], annex["monsters"])
            self.assertEqual(restored_annex["instance"]["phase"], annex["instance"]["phase"])
            self.assertEqual(restored_annex["state_version"], annex["state_version"])
            self.command("travel", "annex-exit")
            for z in range(4, -1, -1):
                self.command("move", [0, 0, z])
            self.walk(1, 2, 3)
            self.assertEqual(
                self.command("travel", "field-path")["monsters"],
                [{"id": "field-mote", "position": [4, 0, 0], "health": 6}],
            )

    def test_tutorial_event_appears_after_the_prerequisite_and_keeps_its_utc_window(self):
        """Publish the event only for the eligible role and show its next UTC window."""
        self.now = 33_000
        open_event = {"id": "station-log", "open": True, "starts_at": 33_000, "ends_at": 33_420}

        def events():
            """Read the selected role's live event list."""
            status, state = request(self.port, "GET", "/world/events", self.token)
            self.assertEqual(status, 200, state)
            return state["events"]

        with self.serve():
            guide = self.create("EventGuide")
            visitor = self.create("EventVisitor")
            self.enter(guide)
            self.assertEqual(events(), [])
            self.assertEqual(self.command("accept", "station-log", status=409), {"error": "prerequisite_missing"})
            self.command("talk", "lab-guide")
            self.assertEqual(events(), [open_event])
            self.assertEqual(self.command("accept", "station-log")["quests"]["station-log"]["deadline"], 33_420)
            self.enter(visitor)
            self.assertEqual(events(), [])

        with self.serve():
            self.enter(guide)
            self.assertEqual(events(), [open_event])
            self.now = 33_420
            self.assertEqual(
                events(),
                [
                    {"id": "station-log", "open": False, "starts_at": 119_400, "ends_at": 119_820},
                ],
            )
            self.assertEqual(self.enter(guide)["quests"]["station-log"]["status"], "expired")
            self.enter(visitor)
            self.assertEqual(events(), [])

    def test_calendar_receipt_cannot_finish_the_next_window_after_travel_and_restart(self):
        """Keep one role's dialogue, travel and event progress through separate restarts.

        A delayed reply may belong to yesterday's turn-in. The receipt must
        still be readable without completing today's newly accepted objective.
        """
        quest = "station-log"
        self.now = 33_000
        with self.serve():
            role = self.create("Station Courier")
            self.enter(role)
            dialogue = self.command("talk", "lab-guide", key="intro")

        with self.serve():
            self.assertEqual(self.enter(role), dialogue)
            self.command("accept", quest)
            self.command("accept", "field-log")
            self.walk(1, 2, 3, 4)
            crossing = self.command("travel", "field-path", key="cross")

        with self.serve():
            self.assertEqual(self.enter(role), crossing)
            self.assertEqual(self.command("travel", "field-path", key="cross"), crossing)
            self.walk(1)
            self.command("gather", "reed-bank")
            self.walk(0)
            self.command("travel", "entry-path")
            self.walk(3, 2, 1, 0)
            self.now = 33_419
            completed = self.command("talk", "lab-guide")
            reward = self.command("turn_in", quest, key="yesterday")
            self.assertEqual(reward["station_credits"], 2)
            self.assertEqual(reward["coins"], completed["coins"] + 1)

        self.now = 119_400
        with self.serve():
            self.enter(role)
            fresh = self.command("accept", quest)
            self.assertEqual(fresh["quests"][quest]["progress"], [0])
            self.assertEqual(self.command("turn_in", quest, key="yesterday"), reward)
            self.assertEqual(self.command("talk", "lab-guide", key="intro"), dialogue)
            self.assertEqual(self.enter(role), fresh)
            self.assertEqual(fresh["quests"]["field-log"]["progress"], [1])
            self.command("talk", "lab-guide")
            today = self.command("turn_in", quest, key="today")
            self.assertEqual(today["station_credits"], 4)
            self.assertEqual(today["coins"], reward["coins"] + 1)

        with self.serve():
            self.assertEqual(self.enter(role), today)
            self.assertEqual(self.command("turn_in", quest, key="today"), today)
            self.command("turn_in", quest, status=409)
            self.assertEqual(self.enter(role), today)

    def test_calendar_objective_cannot_advance_an_offline_party_member_after_expiry(self):
        """Keep a restored shared quest at its saved progress on the deadline."""
        quest = "annex-survey"
        window = {"start_utc_second": 33_000, "duration_seconds": 5}
        profile = CONTENT["quests"][quest]
        self.now = 33_000
        with patch.dict(profile, window=window), self.serve():
            peer = self.create("Offline Surveyor")
            reporter = self.create("Reporting Surveyor")
            for role in (peer, reporter):
                self.enter(role)
                self.command("talk", "lab-guide")
                duration = 5 if role == peer else 20
                with patch.dict(window, duration_seconds=duration):
                    accepted = self.command("accept", quest)["quests"][quest]
                    self.assertEqual(accepted["deadline"], 33_000 + duration)
                for z in range(1, 5):
                    self.command("move", [0, 0, z])
            status, state = request(
                self.port,
                "POST",
                "/world/party",
                self.token,
                {"character_id": reporter, "action": "invite", "target": peer},
            )
            self.assertEqual(status, 200, state)
            instance = self.command("party_travel", "annex-gate")["instance"]
            self.command("talk", "annex-surveyor")

            self.enter(peer)
            status, state = request(self.port, "GET", "/world/party", self.token)
            self.assertEqual(status, 200, state)
            status, state = request(
                self.port,
                "POST",
                "/world/party",
                self.token,
                {"character_id": peer, "action": "accept", "target": state["invitations"][0]["id"]},
            )
            self.assertEqual(status, 200, state)
            self.assertEqual(self.command("party_travel", "annex-gate")["instance"]["id"], instance["id"])
            self.command("talk", "annex-surveyor")

        self.now = 33_005
        with patch.dict(profile, window=window), self.serve():
            self.enter(reporter)
            finished = self.command("talk", "annex-coordinator")
            self.assertEqual(finished["quests"][quest]["progress"], [1, 1])

            restored = self.enter(peer)
            self.assertEqual(
                restored["quests"][quest],
                {
                    "status": "expired",
                    "progress": [1, 0],
                    "deadline": 33_005,
                    "remaining": 0,
                },
            )
            self.command("travel", "annex-exit")
            for z in range(4, -1, -1):
                self.command("move", [0, 0, z])
            self.assertEqual(self.command("turn_in", quest, status=409), {"error": "quest_not_active"})
            self.assertEqual(self.enter(peer)["coins"], restored["coins"])

            self.enter(reporter)
            self.command("travel", "annex-exit")
            for z in range(4, -1, -1):
                self.command("move", [0, 0, z])
            reward = self.command("turn_in", quest, key="valid-survey-reward")
            self.assertEqual(reward["coins"], finished["coins"] + profile["reward"]["coins"])
            self.assertEqual(self.command("turn_in", quest, key="valid-survey-reward"), reward)

    def test_weekly_event_keeps_its_utc_window_across_restarts(self):
        """Open on Monday UTC and give each occurrence independent quest progress."""
        quest = "station-log"
        start, end = 378_600, 379_020
        next_start, next_end = 983_400, 983_820
        closed = {"error": "quest_window_closed"}
        unavailable = {"error": "event_reward_unavailable"}

        def event():
            """Read the selected role's weekly event from the server."""
            status, state = request(self.port, "GET", "/world/events", self.token)
            self.assertEqual(status, 200, state)
            return state["events"][0]

        window = CONTENT["quests"][quest]["window"]
        with patch.dict(window, weekday=0):
            self.now = 292_200
            with self.serve():
                finisher = self.create("WeeklyFinisher")
                pending = self.create("WeeklyPending")
                self.enter(finisher)
                self.command("talk", "lab-guide")
                for now in (292_200, start - 1):
                    with self.subTest(now=now):
                        self.now = now
                        self.assertEqual(
                            event(),
                            {
                                "id": quest,
                                "open": False,
                                "starts_at": start,
                                "ends_at": end,
                            },
                        )
                        self.assertEqual(self.command("accept", quest, status=409), closed)

                self.now = start
                self.assertEqual(event(), {"id": quest, "open": True, "starts_at": start, "ends_at": end})
                self.assertEqual(self.command("accept", quest)["quests"][quest]["deadline"], end)
                self.command("talk", "lab-guide")
                self.command("turn_in", quest)
                self.assertEqual(self.command("accept", quest, status=409), {"error": "quest_already_taken"})
                self.enter(pending)
                self.command("talk", "lab-guide")
                self.command("accept", quest)

            self.now = end - 1
            with self.serve():
                self.assertEqual(
                    self.enter(pending)["quests"][quest],
                    {
                        "status": "active",
                        "progress": [0],
                        "deadline": end,
                        "remaining": 1,
                    },
                )
                self.enter(finisher)
                self.assertIsNone(event()["reward"]["chosen"])

            self.now = end
            with self.serve():
                self.assertEqual(self.enter(pending)["quests"][quest]["status"], "expired")
                self.enter(finisher)
                self.assertEqual(
                    event(),
                    {
                        "id": quest,
                        "open": False,
                        "starts_at": next_start,
                        "ends_at": next_end,
                    },
                )
                self.assertEqual(self.command("accept", quest, status=409), closed)
                self.assertEqual(self.command("claim_event_reward", "fiber", status=409), unavailable)

                self.now = next_start
                self.assertNotIn("reward", event())
                self.assertEqual(self.command("claim_event_reward", "fiber", status=409), unavailable)
                for role in (finisher, pending):
                    self.enter(role)
                    self.assertEqual(
                        self.command("accept", quest)["quests"][quest],
                        {
                            "status": "active",
                            "progress": [0],
                            "deadline": next_end,
                            "remaining": 420,
                        },
                    )

    def test_tutorial_event_reward_choice_is_once_per_completed_window(self):
        """Publish, save and replay one chosen event reward for the completing role."""
        self.now = 33_000
        quest = "station-log"
        action = "claim_event_reward"
        choices = {"tonic": 1, "fiber": 1}
        unavailable = {"error": "event_reward_unavailable"}
        already_claimed = {"error": "event_reward_already_claimed"}

        def reward():
            """Read the selected role's reward offer for the tutorial event."""
            status, state = request(self.port, "GET", "/world/events", self.token)
            self.assertEqual(status, 200, state)
            return state["events"][0].get("reward")

        with self.serve():
            chooser = self.create("EventChooser")
            witness = self.create("EventWitness")
            self.enter(chooser)
            self.command("talk", "lab-guide")
            self.command("accept", quest)
            self.assertIsNone(reward())
            self.assertEqual(self.command(action, "fiber", status=409), unavailable)
            self.command("talk", "lab-guide")
            completed = self.command("turn_in", quest)
            self.assertEqual((completed["xp"], completed["coins"], completed["items"]), (4, 6, {"tonic": 1}))
            self.assertEqual(reward(), {"choices": choices, "chosen": None})
            self.assertEqual(self.command(action, "unknown", status=404), {"error": "event_reward_option_not_found"})
            self.now = 33_419
            chosen = self.command(action, "fiber", key="event-first")
            self.assertEqual(chosen["items"], {"tonic": 1, "fiber": 1})
            self.assertEqual(chosen["quests"][quest]["reward_choice"], "fiber")
            self.assertEqual(
                self.command(action, "tonic", key="event-first", status=409), {"error": "request_id_reused"}
            )
            self.assertEqual(self.command(action, "tonic", status=409), already_claimed)
            self.enter(witness)
            self.command("talk", "lab-guide")
            self.assertIsNone(reward())
            self.assertEqual(self.command(action, "fiber", key="event-first", status=409), unavailable)

        with self.serve():
            self.assertEqual(self.enter(chooser), chosen)
            self.assertEqual(reward(), {"choices": choices, "chosen": "fiber"})
            self.now = 33_420
            self.assertIsNone(reward())
            self.assertEqual(self.command(action, "tonic", status=409), unavailable)
            self.assertEqual(self.command(action, "fiber", key="event-first"), chosen)

            self.now = 119_400
            self.command("accept", quest)
            self.assertEqual(self.command(action, "tonic", status=409), unavailable)
            self.command("talk", "lab-guide")
            self.command("turn_in", quest)
            self.assertEqual(reward(), {"choices": choices, "chosen": None})
            self.assertEqual(self.command(action, "tonic", key="event-next")["items"], {"tonic": 2, "fiber": 1})

    def test_named_event_rewards_keep_separate_choices_and_receipts(self):
        """Keep old requests replayable while claiming two events on one role."""
        self.now = 378_600
        station, weekly = "station-log", "weekly-survey"
        action = "claim_event_reward"
        weekly_quest = {
            "npc": "lab-guide",
            "requires": ["lab-meet-guide"],
            "window": {"start_utc_second": 33_000, "duration_seconds": 420, "weekday": 0},
            "goals": [["talk", "lab-guide", 1]],
            "reward": {"xp": 1, "coins": 0, "items": {}},
        }
        station_choices, weekly_choices = {"tonic": 1, "fiber": 1}, {"reed": 2, "tonic": 3}
        selection = {"event": weekly, "choice": "reed"}

        def events():
            """Return the selected role's HTTP event list keyed by event ID."""
            status, state = request(self.port, "GET", "/world/events", self.token)
            self.assertEqual(status, 200, state)
            return {event["id"]: event for event in state["events"]}

        def saved_state():
            """Read the selected role's committed state and receipts."""
            with closing(sqlite3.connect(self.database)) as database:
                state = database.execute("SELECT state FROM campaign_state").fetchall()
                receipts = database.execute(
                    "SELECT request_id, command, response FROM campaign_requests ORDER BY request_id"
                ).fetchall()
                return state, receipts

        with patch.dict(CONTENT):
            CONTENT.pop("event_rewards", None)
            with self.serve():
                role = self.create("EventSurveyor")
                self.enter(role)
                self.command("talk", "lab-guide")
                self.command("accept", station)
                self.command("talk", "lab-guide")
                self.command("turn_in", station)
                legacy = self.command(action, "fiber", key="station-choice")

        with patch.dict(CONTENT, {"event_rewards": {weekly: weekly_choices}}):
            with patch.dict(CONTENT["quests"], {weekly: weekly_quest}):
                with self.serve():
                    self.enter(role)
                    self.assertEqual(self.command(action, "fiber", key="station-choice"), legacy)
                    self.assertEqual(events()[station]["reward"], {"choices": station_choices, "chosen": "fiber"})
                    self.assertEqual(
                        events()[weekly],
                        {
                            "id": weekly,
                            "open": True,
                            "starts_at": 378_600,
                            "ends_at": 379_020,
                        },
                    )
                    self.assertEqual(self.command(action, selection, status=409), {"error": "event_reward_unavailable"})
                    self.command("accept", weekly)
                    self.command("talk", "lab-guide")
                    self.command("turn_in", weekly)
                    self.assertEqual(events()[weekly]["reward"], {"choices": weekly_choices, "chosen": None})
                    before = saved_state()
                    self.assertEqual(
                        self.command(action, {"event": weekly, "choice": "fiber"}, status=404),
                        {"error": "event_reward_option_not_found"},
                    )
                    self.assertEqual(
                        self.command(action, selection, key="station-choice", status=409),
                        {"error": "request_id_reused"},
                    )
                    self.assertEqual(saved_state(), before)
                    chosen = self.command(action, selection, key="weekly-choice")
                    self.assertEqual(chosen["items"], {"tonic": 1, "fiber": 1, "reed": 2})

                with self.serve():
                    self.assertEqual(self.enter(role), chosen)
                    self.assertEqual(events()[weekly]["reward"], {"choices": weekly_choices, "chosen": "reed"})
                    before = saved_state()
                    self.assertEqual(self.command(action, "fiber", key="station-choice"), legacy)
                    self.assertEqual(
                        self.command(action, {"choice": "reed", "event": weekly}, key="weekly-choice"), chosen
                    )
                    for target in ("tonic", {"event": weekly, "choice": "tonic"}):
                        with self.subTest(target=target):
                            self.assertEqual(
                                self.command(action, target, status=409), {"error": "event_reward_already_claimed"}
                            )
                    with patch.dict(CONTENT):
                        del CONTENT["event_reward"]
                        CONTENT["event_rewards"] = {station: station_choices, weekly: weekly_choices}
                        self.assertEqual(
                            self.command(action, "tonic", status=400), {"error": "event_reward_event_required"}
                        )
                    self.assertEqual(saved_state(), before)

    def test_owner_profile_weekly_survey_uses_its_own_window_and_rewards(self):
        """Keep authored weekly choices and receipts independent across windows."""
        self.now = 378_600
        weekly = "weekly-survey"
        action = "claim_event_reward"
        first_choice = {"event": weekly, "choice": "reed"}
        next_choice = {"event": weekly, "choice": "tonic"}
        choices = {"reed": 2, "tonic": 3}
        unavailable = {"error": "event_reward_unavailable"}

        def events():
            """Read the authored event schedule for the current role."""
            status, state = request(self.port, "GET", "/world/events", self.token)
            self.assertEqual(status, 200, state)
            return {event["id"]: event for event in state["events"]}

        with self.serve():
            role = self.create("WeeklySurveyor")
            self.enter(role)
            self.assertNotIn(weekly, events())
            self.finish_field()
            self.assertEqual(
                events().get(weekly),
                {
                    "id": weekly,
                    "open": True,
                    "starts_at": 378_600,
                    "ends_at": 379_020,
                },
            )
            self.command("accept", weekly)
            self.command("talk", "lab-guide")
            completed = self.command("turn_in", weekly)
            self.assertEqual(events()[weekly]["reward"], {"choices": choices, "chosen": None})
            awarded = self.command(action, first_choice, key="first-survey-choice")
            self.assertEqual(awarded["items"]["reed"], completed["items"].get("reed", 0) + 2)

        self.now = 379_020
        with self.serve():
            self.assertEqual(self.enter(role)["items"], awarded["items"])
            self.assertEqual(
                events()[weekly],
                {
                    "id": weekly,
                    "open": False,
                    "starts_at": 983_400,
                    "ends_at": 983_820,
                },
            )
            self.assertEqual(self.command(action, next_choice, status=409), unavailable)
            self.assertEqual(self.command(action, first_choice, key="first-survey-choice"), awarded)

            self.now = 983_400
            self.assertNotIn("reward", events()[weekly])
            self.assertEqual(self.command(action, next_choice, status=409), unavailable)
            self.command("accept", weekly)
            self.command("talk", "lab-guide")
            self.command("turn_in", weekly)
            self.assertEqual(events()[weekly]["reward"], {"choices": choices, "chosen": None})
            next_award = self.command(action, next_choice, key="next-survey-choice")
            self.assertEqual(
                next_award["items"],
                {
                    **awarded["items"],
                    "tonic": awarded["items"].get("tonic", 0) + 3,
                },
            )
            self.assertEqual(self.command(action, first_choice, key="first-survey-choice"), awarded)
            self.assertEqual(self.enter(role)["items"], next_award["items"])
            self.assertEqual(events()[weekly]["reward"], {"choices": choices, "chosen": "tonic"})

    def test_tutorial_event_reward_rolls_back_if_its_receipt_is_not_saved(self):
        """Preserve the unclaimed event reward until its receipt can be saved."""
        self.now = 33_000
        with self.serve():
            character = self.create("EventRetry")
            self.enter(character)
            self.command("talk", "lab-guide")
            self.command("accept", "station-log")
            self.command("talk", "lab-guide")
            before = self.command("turn_in", "station-log")
            with closing(sqlite3.connect(self.database)) as database:
                database.execute("""
                    CREATE TRIGGER skip_event_receipt BEFORE INSERT ON campaign_requests
                    WHEN NEW.request_id = 'event-retry'
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(
                self.command("claim_event_reward", "fiber", key="event-retry", status=503),
                {"error": "storage_unavailable"},
            )
            self.assertEqual(self.enter(character), before)

        with self.serve():
            self.assertEqual(self.enter(character), before)
            with closing(sqlite3.connect(self.database)) as database:
                database.execute("DROP TRIGGER skip_event_receipt")
            chosen = self.command("claim_event_reward", "fiber", key="event-retry")
            self.assertEqual(chosen["items"], {"tonic": 1, "fiber": 1})
            self.assertEqual(self.command("claim_event_reward", "fiber", key="event-retry"), chosen)

    def test_trial_progress_is_once_per_role_and_replays_under_the_default_profile(self):
        """Award one authored step with its receipt, even across a profile change."""
        action = "claim_trial_progress"
        profile = {"trial_progress": {"requires": "lab-meet-guide", "reward": {"item": "fiber", "quantity": 2}}}
        with self.serve():
            role = self.create("TrialLearner")
            self.assertNotIn("trial_progress", self.enter(role))
            self.assertEqual(self.command(action, status=400), {"error": "unknown_action"})

        with patch.dict(CONTENT, profile), self.serve():
            before = self.enter(role)
            self.assertEqual(before["trial_progress"], "locked")
            self.assertEqual(self.command(action, key="trial", status=409), {"error": "prerequisite_missing"})
            self.assertEqual(self.enter(role), before)
            ready = self.command("talk", "lab-guide")
            self.assertEqual(ready["trial_progress"], "available")
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_trial_receipt BEFORE INSERT ON campaign_requests
                    WHEN NEW.request_id = 'trial' BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(self.command(action, key="trial", status=503), {"error": "storage_unavailable"})
            self.assertEqual(self.enter(role), ready)
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("DROP TRIGGER skip_trial_receipt")
            receipt = self.command(action, key="trial")
            self.assertEqual(receipt["trial_progress"], "complete")
            self.assertEqual(receipt["items"], ready["items"] | {"fiber": 2})
            self.assertEqual(self.command(action, status=409), {"error": "trial_progress_already_claimed"})
            other = self.create("OtherTrialLearner")
            self.assertEqual(self.enter(other)["trial_progress"], "locked")

        with self.serve():
            state = self.enter(role)
            self.assertNotIn("trial_progress", state)
            self.assertEqual(self.command(action, key="trial"), receipt)
            self.assertEqual(self.command(action, status=400), {"error": "unknown_action"})
            self.assertEqual(self.enter(role), state)

    def test_trial_progress_validates_unique_costume_quantity_at_startup(self):
        """Reject an impossible reward while allowing one costume or a stack."""
        rule = {"requires": "lab-meet-guide"}
        invalid = rule | {"reward": {"item": "survey-coat", "quantity": 2}}
        with (
            patch.dict(CONTENT, {"trial_progress": invalid}),
            self.assertRaisesRegex(
                ValueError,
                "Trial progress requires quantity 1 for a unique costume",
            ),
        ):
            with self.serve():
                pass

        for item, quantity in (("survey-coat", 1), ("fiber", 3)):
            profile = {"trial_progress": rule | {"reward": {"item": item, "quantity": quantity}}}
            with self.subTest(item=item), patch.dict(CONTENT, profile), self.serve():
                self.enter(self.create(f"Trial Reward {quantity}"))
                self.command("talk", "lab-guide")
                claim = self.command("claim_trial_progress")
                self.assertEqual(claim["items"], {"tonic": 1, item: quantity})

    def test_station_credits_exchange_preserves_its_fee_and_receipt_after_restart(self):
        """Exchange credits earned by one role and save both balances with the receipt."""
        self.now = 32_999
        action = "exchange_station_credits"
        request_id = "station-exchange"
        unavailable = {"error": "insufficient_station_credits"}
        with self.serve():
            trader = self.create("StationTrader")
            visitor = self.create("StationVisitor")
            self.enter(trader)
            self.command("talk", "lab-guide")
            self.assertEqual(self.command(action, 1, status=409), unavailable)
            self.assertEqual(self.command("accept", "station-log", status=409), {"error": "quest_window_closed"})
            self.assertEqual(self.enter(trader)["station_credits"], 0)
            status, catalog = request(self.port, "GET", "/world/catalog")
            self.assertEqual(status, 200)
            self.assertEqual(
                catalog["station_exchange"],
                {
                    "npc": "lab-guide",
                    "coins_per_credit": 4,
                    "fee": 1,
                    "max_credits": 2,
                },
            )

            self.now = 33_000
            self.assertEqual(self.command("accept", "station-log")["station_credits"], 0)
            self.command("talk", "lab-guide")
            funded = self.command("turn_in", "station-log", key="station-funds")
            self.assertEqual((funded["station_credits"], funded["coins"]), (2, 6))
            self.assertEqual(self.command("turn_in", "station-log", key="station-funds"), funded)
            for amount in (False, 0, -1, 3, 1.0, "1"):
                with self.subTest(amount=amount):
                    self.assertEqual(
                        self.command(action, amount, status=400), {"error": "invalid_station_credit_amount"}
                    )
            self.assertEqual(self.enter(trader), funded)

            with closing(sqlite3.connect(self.database)) as database:
                database.execute("""
                    CREATE TRIGGER skip_station_exchange BEFORE INSERT ON campaign_requests
                    WHEN NEW.request_id = 'station-exchange'
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(self.command(action, 2, key=request_id, status=503), {"error": "storage_unavailable"})
            self.assertEqual(self.enter(trader), funded)
            with closing(sqlite3.connect(self.database)) as database:
                database.execute("DROP TRIGGER skip_station_exchange")

            exchanged = self.command(action, 2, key=request_id)
            self.assertEqual((exchanged["station_credits"], exchanged["coins"]), (0, 13))
            self.assertEqual(self.command(action, 1, key=request_id, status=409), {"error": "request_id_reused"})
            other = self.enter(visitor)
            self.assertEqual(self.command(action, 2, key=request_id, status=409), unavailable)
            self.assertEqual(self.enter(visitor), other)
            self.assertEqual((other["station_credits"], other["coins"]), (0, 5))

        with self.serve():
            self.assertEqual(self.enter(trader), exchanged)
            self.assertEqual(self.command(action, 2, key=request_id), exchanged)
            self.assertEqual(self.command(action, 1, status=409), unavailable)
            self.assertEqual(self.enter(trader), exchanged)
            self.now = 119_400
            self.command("accept", "station-log")
            self.command("talk", "lab-guide")
            next_reward = self.command("turn_in", "station-log")
            partial_trade = self.command(action, 1)
            self.assertEqual((partial_trade["station_credits"], partial_trade["coins"]), (1, next_reward["coins"] + 3))

    def test_daily_reward_requires_the_intro_and_persists_once_per_utc_day(self):
        """Claim one daily supply after the intro and carry it across restarts."""

        def reward_status():
            """Read the selected role's current daily reward status."""
            status, state = request(self.port, "GET", "/world/daily-reward", self.token)
            self.assertEqual(status, 200, state)
            return state["daily_reward"]

        self.now = int(datetime(2024, 1, 1, 23, 59, 59, tzinfo=UTC).timestamp())
        with self.serve():
            status, catalog = request(self.port, "GET", "/world/catalog")
            self.assertEqual(status, 200)
            self.assertEqual(catalog["daily_reward"], {"id": "daily-supplies", "item": "tonic", "quantity": 1})
            avatar = self.create("Daily Explorer")
            self.enter(avatar)
            self.assertEqual(
                self.command("claim_daily_reward", "daily-supplies", status=409), {"error": "daily_reward_locked"}
            )
            self.assertEqual(reward_status(), {"day": "2024-01-01", "claimed_on": None, "available": False})
            introduced = self.command("talk", "lab-guide")
            self.assertTrue(reward_status()["available"])
            self.assertEqual(
                self.command("claim_daily_reward", "unknown", status=404), {"error": "daily_reward_not_found"}
            )

            with closing(sqlite3.connect(self.database)) as database:
                database.execute("""
                    CREATE TRIGGER skip_daily_save BEFORE UPDATE OF state ON campaign_state
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(
                self.command("claim_daily_reward", "daily-supplies", status=503, key="daily-first"),
                {"error": "storage_unavailable"},
            )
            self.assertEqual(self.enter(avatar), introduced)
            self.assertTrue(reward_status()["available"])
            with closing(sqlite3.connect(self.database)) as database:
                database.execute("DROP TRIGGER skip_daily_save")

            first = self.command("claim_daily_reward", "daily-supplies", key="daily-first")
            self.assertEqual(first["items"], {"tonic": 2})
            first_status = {"day": "2024-01-01", "claimed_on": "2024-01-01", "available": False}
            self.assertEqual(reward_status(), first_status)
            status, receipt = request(
                self.port,
                "POST",
                "/world/action",
                self.token,
                {
                    "character_id": avatar,
                    "request_id": "daily-first",
                    "action": "claim_daily_reward",
                    "target": "daily-supplies",
                },
            )
            self.assertEqual(
                (status, receipt),
                (
                    200,
                    {
                        "event": "claim_daily_reward",
                        "campaign": first,
                        "daily_reward": first_status,
                    },
                ),
            )
            self.assertEqual(
                self.command("claim_daily_reward", "daily-supplies", status=409),
                {"error": "daily_reward_already_claimed"},
            )
            other = self.create("Daily Partner")
            self.enter(other)
            self.command("talk", "lab-guide")
            self.assertEqual(
                self.command("claim_daily_reward", "daily-supplies", key="daily-first")["items"], {"tonic": 2}
            )
            self.assertEqual(self.enter(avatar), first)

        with self.serve():
            self.assertEqual(self.enter(avatar), first)
            self.now += 1
            self.assertEqual(reward_status(), {"day": "2024-01-02", "claimed_on": "2024-01-01", "available": True})
            second = self.command("claim_daily_reward", "daily-supplies", key="daily-second")
            self.assertEqual(second["items"], {"tonic": 3})
            self.assertEqual(reward_status(), {"day": "2024-01-02", "claimed_on": "2024-01-02", "available": False})

        with self.serve():
            self.assertEqual(self.enter(avatar), second)
            self.assertEqual(self.command("claim_daily_reward", "daily-supplies", key="daily-second"), second)

    def test_daily_and_event_rewards_persist_independently_for_the_same_role(self):
        """Keep both claim scopes and receipts independent in either claim order."""
        self.now = 33_000
        daily = ("claim_daily_reward", "daily-supplies")
        event = ("claim_event_reward", "fiber")
        claims = {
            daily: ("daily-claim", "daily_reward_already_claimed"),
            event: ("event-claim", "event_reward_already_claimed"),
        }

        for order, name in (((daily, event), "Daily First"), ((event, daily), "Event First")):
            with self.subTest(order=order):
                with self.serve():
                    role = self.create(name)
                    self.enter(role)
                    self.command("talk", "lab-guide")
                    self.command("accept", "station-log")
                    self.command("talk", "lab-guide")
                    before = self.command("turn_in", "station-log")
                    self.assertEqual(before["items"], {"tonic": 1})
                    receipts = {}
                    for action, target in order:
                        key, _ = claims[action, target]
                        receipts[action, target] = self.command(action, target, key=key)
                    self.assertEqual(self.enter(role)["items"], {"tonic": 2, "fiber": 1})

                with self.serve():
                    saved = self.enter(role)
                    self.assertEqual(saved, receipts[order[-1]])
                    self.assertEqual(saved["quests"]["station-log"]["reward_choice"], "fiber")
                    for action, target in order:
                        key, error = claims[action, target]
                        self.assertEqual(self.command(action, target, key=key), receipts[action, target])
                        self.assertEqual(self.command(action, target, status=409), {"error": error})
                    self.assertEqual(
                        self.command(event[0], "tonic", status=409),
                        {"error": "event_reward_already_claimed"},
                    )
                    self.assertEqual(self.enter(role), saved)

    def test_daily_activeness_claims_both_tiers_once_per_role_and_utc_day(self):
        """Earn independent daily activity rewards and restore them after a restart."""

        def activeness():
            """Read the selected role's UTC activity and reward status."""
            status, state = request(self.port, "GET", "/world/daily-reward", self.token)
            self.assertEqual(status, 200, state)
            self.assertIn("activeness", state)
            return state["activeness"]

        action = "claim_activeness_reward"
        lower = "field-supplies"
        higher = "field-bundle"
        locked = {"error": "activeness_reward_locked"}
        claimed = {"error": "activeness_reward_already_claimed"}
        self.now = int(datetime(2024, 1, 1, 23, 59, 59, tzinfo=UTC).timestamp())
        with self.serve():
            avatar = self.create("Field Explorer")
            self.enter(avatar)
            self.assertEqual(
                activeness(),
                {
                    "day": "2024-01-01",
                    "points": 0,
                    "rewards": {
                        lower: {"required_points": 1, "claimed_on": None, "available": False},
                        higher: {"required_points": 2, "claimed_on": None, "available": False},
                    },
                },
            )
            self.assertEqual(self.command(action, lower, status=409), locked)
            self.assertEqual(self.command(action, "unknown", status=404), {"error": "activeness_reward_not_found"})

            self.command("talk", "lab-guide")
            self.walk(1, 2, 3, 4)
            self.command("travel", "field-path")
            self.command("travel", "entry-path")
            self.command("travel", "field-path")
            progress = activeness()
            self.assertEqual(progress["points"], 1)
            self.assertTrue(progress["rewards"][lower]["available"])
            self.assertEqual(self.command(action, higher, status=409), locked)
            first = self.command(action, lower, key="activity-first")
            self.assertEqual(first["items"], {"tonic": 2})

            self.walk(1)
            self.command("gather", "reed-bank")
            self.walk(0)
            self.command("travel", "entry-path")
            self.command("travel", "field-path")
            self.walk(1)
            gathered = self.command("gather", "reed-bank")
            progress = activeness()
            self.assertEqual(progress["points"], 2)
            self.assertFalse(progress["rewards"][lower]["available"])
            self.assertTrue(progress["rewards"][higher]["available"])
            self.assertEqual(
                self.command(action, higher, key="activity-first", status=409), {"error": "request_id_reused"}
            )

            with closing(sqlite3.connect(self.database)) as database:
                database.execute("""
                    CREATE TRIGGER skip_activity_receipt BEFORE INSERT ON campaign_requests
                    WHEN NEW.request_id = 'activity-higher' BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(
                self.command(action, higher, key="activity-higher", status=503), {"error": "storage_unavailable"}
            )
            self.assertEqual(self.enter(avatar), gathered)
            self.assertEqual(activeness(), progress)
            with closing(sqlite3.connect(self.database)) as database:
                database.execute("DROP TRIGGER skip_activity_receipt")

            second = self.command(action, higher, key="activity-higher")
            self.assertEqual(second["items"], {"reed": 2, "tonic": 2, "fiber": 1})
            same_day = activeness()
            for tier in (lower, higher):
                self.assertEqual(same_day["rewards"][tier]["claimed_on"], "2024-01-01")
                self.assertEqual(self.command(action, tier, status=409), claimed)

            other = self.create("Other Explorer")
            self.enter(other)
            self.assertEqual(activeness()["points"], 0)
            self.assertEqual(self.command(action, higher, status=409), locked)

        with self.serve():
            self.assertEqual(self.enter(avatar), second)
            self.assertEqual(activeness(), same_day)
            self.assertEqual(self.command(action, lower, key="activity-first"), first)
            self.assertEqual(self.command(action, higher, key="activity-higher"), second)

            self.now += 1
            self.assertEqual((activeness()["day"], activeness()["points"]), ("2024-01-02", 0))
            self.assertEqual(self.command(action, higher, status=409), locked)
            self.assertEqual(self.command(action, higher, key="activity-higher"), second)
            self.assertEqual(self.enter(avatar), second)
            self.walk(0)
            self.command("travel", "entry-path")
            self.command("travel", "field-path")
            self.assertEqual(self.command(action, lower)["items"]["tonic"], 3)
            self.walk(1)
            self.command("gather", "reed-bank")
            self.assertEqual(self.command(action, higher)["items"]["fiber"], 2)
            for tier in (lower, higher):
                self.assertEqual(activeness()["rewards"][tier]["claimed_on"], "2024-01-02")

    def test_tutorial_companion_ownership_and_activation_survive_role_switch_and_restart(self):
        """Claim a companion once and preserve each role's own active state."""
        companion = "field-scout"

        def companion_state():
            """Read the selected role's companion from its regular world snapshot."""
            status, state = request(self.port, "GET", "/world/state", self.token)
            self.assertEqual(status, 200, state)
            return state["campaign"]["companion"]

        with self.serve():
            owner, other = (self.create(name) for name in ("Scout Keeper", "Scout Visitor"))
            self.enter(owner)
            self.assertEqual(self.command("claim_companion", companion, status=409), {"error": "companion_locked"})
            status, catalog = request(self.port, "GET", "/world/catalog")
            self.assertEqual(status, 200)
            self.assertEqual(
                catalog["companion"], {"id": companion, "name": "Field Scout", "requires": "lab-meet-guide"}
            )
            locked = companion_state()
            self.assertEqual(
                (locked["id"], locked["claimable"], locked["owned"], locked["active"]), (companion, False, False, False)
            )

            self.command("talk", "lab-guide")
            self.assertEqual(companion_state(), locked | {"claimable": True})
            self.assertEqual(self.command("summon_companion", companion, status=409), {"error": "companion_not_owned"})
            self.assertEqual(self.command("claim_companion", "unknown", status=404), {"error": "companion_not_found"})
            claimed = self.command("claim_companion", companion, key="companion-claim")
            self.assertEqual(self.command("claim_companion", companion, key="companion-claim"), claimed)
            inactive = locked | {"owned": True}
            self.assertEqual(claimed["companion"], inactive)
            self.assertEqual(
                self.command("claim_companion", companion, status=409), {"error": "companion_already_claimed"}
            )
            active = inactive | {"active": True}
            self.assertEqual(self.command("summon_companion", companion)["companion"], active)

            self.enter(other)
            self.command("talk", "lab-guide")
            self.assertEqual(companion_state(), locked | {"claimable": True})
            self.assertEqual(self.command("dismiss_companion", companion, status=409), {"error": "companion_not_owned"})
            self.assertEqual(self.enter(owner)["companion"], active)

        with self.serve():
            self.enter(owner)
            self.assertEqual(companion_state(), active)
            self.assertEqual(self.command("dismiss_companion", companion)["companion"], inactive)

        with self.serve():
            self.enter(owner)
            self.assertEqual(companion_state(), inactive)
            self.assertEqual(self.command("summon_companion", companion)["companion"], active)
            self.enter(other)
            self.assertEqual(companion_state(), locked | {"claimable": True})

    def test_quest_turn_in_grants_field_scout_atomically_and_survives_restart(self):
        """Grant the authored Field Scout once with the completing quest receipt."""
        quest_id = "field-study"
        companion = "field-scout"
        profile = CONTENT["quests"][quest_id]
        quest = profile | {"reward": profile["reward"] | {"companion": companion}}
        with patch.dict(CONTENT["quests"], {quest_id: quest}):
            with self.serve():
                owner = self.create("Quest Companion Keeper")
                self.enter(owner)
                self.prepare_field_study()
                ready = self.enter(owner)

                with closing(sqlite3.connect(self.database)) as database:
                    database.execute("""
                        CREATE TRIGGER skip_companion_quest_receipt BEFORE INSERT ON campaign_requests
                        WHEN NEW.request_id = 'field-scout-reward'
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                self.assertEqual(
                    self.command("turn_in", quest_id, status=503, key="field-scout-reward"),
                    {"error": "storage_unavailable"},
                )
                self.assertEqual(self.enter(owner), ready)
                with closing(sqlite3.connect(self.database)) as database:
                    (saved,) = database.execute(
                        "SELECT state FROM campaign_state WHERE character_id = ?", (owner,)
                    ).fetchone()
                    database.execute("DROP TRIGGER skip_companion_quest_receipt")
                self.assertNotIn("companion_activations", json.loads(saved))

                awarded = self.command("turn_in", quest_id, key="field-scout-reward")
                self.assertEqual(
                    awarded["companion"],
                    {
                        "id": companion,
                        "name": "Field Scout",
                        "requires": "lab-meet-guide",
                        "claimable": False,
                        "owned": True,
                        "active": False,
                    },
                )
                self.assertEqual(self.command("turn_in", quest_id, key="field-scout-reward"), awarded)
                self.assertEqual(
                    self.command("claim_companion", companion, status=409), {"error": "companion_already_claimed"}
                )
                with closing(sqlite3.connect(self.database)) as database:
                    (saved,) = database.execute(
                        "SELECT state FROM campaign_state WHERE character_id = ?", (owner,)
                    ).fetchone()
                self.assertEqual(json.loads(saved)["companion_activations"], {companion: False})

            with self.serve():
                restored = self.enter(owner)
                self.assertEqual(restored["companion"], awarded["companion"])

    def test_quest_companion_reward_keeps_an_already_active_field_scout(self):
        """Keep the existing companion and its active state when the quest is turned in."""
        quest_id = "field-study"
        companion = "field-scout"
        profile = CONTENT["quests"][quest_id]
        quest = profile | {"reward": profile["reward"] | {"companion": companion}}
        with patch.dict(CONTENT["quests"], {quest_id: quest}):
            with self.serve():
                owner = self.create("Existing Companion Keeper")
                self.enter(owner)
                self.command("talk", "lab-guide")
                self.command("claim_companion", companion)
                self.command("summon_companion", companion)
                self.prepare_field_study()
                awarded = self.command("turn_in", quest_id)

                self.assertEqual(
                    awarded["companion"],
                    {
                        "id": companion,
                        "name": "Field Scout",
                        "requires": "lab-meet-guide",
                        "claimable": False,
                        "owned": True,
                        "active": True,
                    },
                )
                with closing(sqlite3.connect(self.database)) as database:
                    (saved,) = database.execute(
                        "SELECT state FROM campaign_state WHERE character_id = ?", (owner,)
                    ).fetchone()
                self.assertEqual(json.loads(saved)["companion_activations"], {companion: True})

    def test_companion_training_changes_gather_reach_only_while_active(self):
        """Spend one earned material and restore the effect on resummoning after restart."""
        companion = "field-scout"
        with self.serve():
            owner, other = (self.create(name) for name in ("Scout Trainer", "Second Scout"))
            self.enter(owner)
            self.assertEqual(self.command("train_companion", companion, status=409), {"error": "companion_not_owned"})
            self.command("talk", "lab-guide")
            self.command("claim_companion", companion)
            self.assertEqual(self.command("train_companion", companion, status=409), {"error": "companion_not_active"})
            active = self.command("summon_companion", companion)
            self.assertEqual(active["companion_progress"], {"rank": 1, "gather_reach": 1})
            self.assertEqual(
                self.command("train_companion", companion, status=409), {"error": "companion_material_missing"}
            )
            self.assertEqual(self.enter(owner), active)
            with closing(sqlite3.connect(self.database)) as database:
                (saved,) = database.execute(
                    "SELECT state FROM campaign_state WHERE character_id = ?", (owner,)
                ).fetchone()
            self.assertNotIn("companion_rank", json.loads(saved))

            self.walk(1, 2, 3, 4)
            self.command("travel", "field-path")
            for attempt in range(2):
                if attempt:
                    self.now += 8
                self.walk(1, 2)
                self.command("use_skill", "field-mote", skill="spark")
                self.walk(3)
                defeated = self.command("use_skill", "field-mote", skill="strike")
                self.walk(2, 1, 0)
            self.assertEqual(defeated["items"]["fiber"], 2)
            self.assertEqual(self.command("gather", "reed-bank", status=409), {"error": "node_out_of_range"})
            dismissed = self.command("dismiss_companion", companion)
            self.assertEqual(self.command("train_companion", companion, status=409), {"error": "companion_not_active"})
            self.assertEqual(self.enter(owner), dismissed)
            self.command("summon_companion", companion)

            trained = self.command("train_companion", companion, key="training-once")
            self.assertEqual(trained["companion_progress"], {"rank": 2, "gather_reach": 2})
            self.assertEqual(trained["items"]["fiber"], 1)
            self.assertEqual(self.command("train_companion", companion, key="training-once"), trained)
            self.assertEqual(self.command("train_companion", companion, status=409), {"error": "companion_rank_cap"})
            self.assertEqual(self.enter(owner), trained)
            gathered = self.command("gather", "reed-bank")
            self.assertEqual(gathered["items"], {"tonic": 1, "fiber": 1, "reed": 1})
            self.command("dismiss_companion", companion)
            self.command("travel", "entry-path")
            inactive = self.command("travel", "field-path")
            self.assertEqual(inactive["companion_progress"], {"rank": 2, "gather_reach": 1})
            self.assertEqual(self.command("gather", "reed-bank", status=409), {"error": "node_out_of_range"})

        with self.serve():
            self.assertEqual(self.enter(owner), inactive)
            self.assertEqual(self.command("train_companion", companion, key="training-once"), trained)
            self.assertEqual(self.enter(owner), inactive)
            self.assertEqual(
                self.command("summon_companion", companion)["companion_progress"], {"rank": 2, "gather_reach": 2}
            )
            self.assertEqual(self.command("gather", "reed-bank")["items"]["reed"], 2)
            self.enter(other)
            self.command("talk", "lab-guide")
            self.command("claim_companion", companion)
            self.assertEqual(
                self.command("summon_companion", companion)["companion_progress"], {"rank": 1, "gather_reach": 1}
            )

    def test_companion_skill_book_is_spent_once_and_restores_its_effect(self):
        """Learn one compatible book and restore its active effect after login."""
        companion, book = "field-scout", "fern-fieldbook"
        learn = "learn_companion_skill"
        with self.serve():
            owner, other = (self.create(name) for name in ("Fern Reader", "Second Reader"))
            self.enter(owner)
            self.command("talk", "lab-guide")
            self.command("claim_companion", companion)
            self.command("summon_companion", companion)
            self.assertEqual(self.command(learn, book, status=409), {"error": "companion_book_missing"})
            self.walk(1, 2, 3, 4)
            self.command("travel", "field-path")
            for item in (book, book, "lichen-fieldbook", "shoal-fieldbook"):
                before = self.command("buy", item)
            self.assertEqual(self.command("gather", "reed-bank", status=409), {"error": "node_out_of_range"})
            self.assertEqual(
                self.command(learn, "shoal-fieldbook", status=409), {"error": "companion_book_incompatible"}
            )
            self.assertEqual(self.enter(owner), before)

            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_learning_receipt BEFORE INSERT ON campaign_requests
                    WHEN NEW.request_id = 'learn-rollback'
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(
                self.command(learn, book, key="learn-rollback", status=503), {"error": "storage_unavailable"}
            )
            self.assertEqual(self.enter(owner), before)

            learned = self.command(learn, book, key="study-book")
            self.assertEqual(learned["items"], before["items"] | {book: 1})
            self.assertEqual(
                learned["companion_progress"],
                {
                    "rank": 1,
                    "gather_reach": 2,
                    "skill": {"id": "fern-sense", "slot": "fieldcraft"},
                },
            )
            self.assertEqual(self.command(learn, book, key="study-book"), learned)
            for item in (book, "lichen-fieldbook"):
                self.assertEqual(self.command(learn, item, status=409), {"error": "companion_skill_slot_occupied"})
            self.assertEqual(self.enter(owner), learned)
            inactive = self.command("dismiss_companion", companion)
            self.assertEqual(inactive["companion_progress"]["gather_reach"], 1)

        with self.serve():
            self.assertEqual(self.enter(other)["companion_progress"], {"rank": None, "gather_reach": 1})
            self.assertEqual(self.command(learn, book, key="study-book", status=409), {"error": "companion_not_owned"})
            self.assertEqual(self.enter(owner), inactive)
            self.assertEqual(self.command(learn, book, key="study-book"), learned)
            self.assertEqual(self.enter(owner), inactive)
            self.assertEqual(self.command("gather", "reed-bank", status=409), {"error": "node_out_of_range"})
            restored = self.command("summon_companion", companion)
            self.assertEqual(restored["companion_progress"], learned["companion_progress"])
            self.assertEqual(self.command("gather", "reed-bank")["items"], learned["items"] | {"reed": 1})

            self.enter(other)
            self.command("talk", "lab-guide")
            self.command("claim_companion", companion)
            self.walk(1, 2, 3, 4)
            self.command("travel", "field-path")
            self.command("buy", "lichen-fieldbook")
            studied = self.command(learn, "lichen-fieldbook", key="study-book")
            self.assertNotIn("lichen-fieldbook", studied["items"])
            self.assertEqual(
                studied["companion_progress"],
                {
                    "rank": 1,
                    "gather_reach": 1,
                    "skill": {"id": "lichen-sense", "slot": "fieldcraft"},
                },
            )
            self.assertEqual(self.command("summon_companion", companion)["companion_progress"]["gather_reach"], 3)

    def test_practice_pet_skill_book_uses_role_backpack_and_restores_skill(self):
        """Spend a Global backpack book once and expose its saved pet skill after reentry."""
        book, species = 930001, 930002
        profile = {str(book): {"item_id": book, "pet_data_id": species, "skill_id": "sprout-sense", "slot": "forage"}}
        spawn, npc_id = (1, 0, 1), 930003
        scene = Scene(
            930004,
            spawn,
            npcs=(SceneNpc(npc_id, species, spawn, 1, 0),),
            practice_pet={
                "role_id": 1,
                "data_id": species,
                "name": "Sproutfin",
                "tame_target_id": npc_id,
            },
        )
        bag = {"slots": 2, "items": {str(book): {"max_stack": 10, "bound": True}}}
        with patch.dict(CONTENT, {"practice_pet_skill_books": profile}):
            with (
                self.serve() as web,
                GlobalGameServer(
                    web,
                    0,
                    scene,
                    send_mask=b"local-test-mask",
                    scene_players=True,
                    bag=bag,
                ) as game,
            ):
                account_id = self.token.partition(".")[0]
                owner = game.create_role(account_id, "SkillPetOwner", {2: 0, 3: 1}, ())["id"]
                self.assertTrue(game.grant_practice_tame(account_id, scene.practice_pet))
                other = self.create("Other Skill Role")
                self.enter(other)
                self.assertEqual(
                    self.command("learn_companion_skill", str(book), status=409), {"error": "companion_not_owned"}
                )
                self.assertNotIn("practice_pet", request(self.port, "GET", "/world/state", self.token)[1])
                self.enter(owner)
                self.assertEqual(
                    self.command("learn_companion_skill", str(book), status=409), {"error": "companion_book_missing"}
                )
                with closing(web.connect()) as database, database:
                    self.assertIsNotNone(add_items(database, owner, game.bag, book, 2))
                    database.execute("""
                        CREATE TRIGGER skip_pet_skill BEFORE UPDATE OF skill_id ON global_practice_tames
                        BEGIN SELECT RAISE(IGNORE); END
                    """)

                body = {
                    "character_id": owner,
                    "request_id": "learn-pet-rollback",
                    "action": "learn_companion_skill",
                    "target": str(book),
                }
                failed = request(self.port, "POST", "/world/action", self.token, body)
                self.assertEqual(failed, (503, {"error": "storage_unavailable"}))
                with closing(web.connect()) as database, database:
                    self.assertEqual(database.execute("SELECT quantity FROM global_bag").fetchone()[0], 2)
                    database.execute("DROP TRIGGER skip_pet_skill")

                body["request_id"] = "learn-pet-book"
                status, learned = request(self.port, "POST", "/world/action", self.token, body)
                self.assertEqual(status, 200, learned)
                self.assertEqual(
                    learned["practice_pet"],
                    {"data_id": species, "name": "Sproutfin", "skill": {"id": "sprout-sense", "slot": "forage"}},
                )
                self.assertEqual(request(self.port, "POST", "/world/action", self.token, body), (200, learned))
                self.assertEqual(
                    self.command("learn_companion_skill", str(book), status=409),
                    {"error": "companion_skill_slot_occupied"},
                )
                self.assertEqual(
                    request(self.port, "GET", "/world/state", self.token)[1]["practice_pet"], learned["practice_pet"]
                )

            with self.serve():
                self.enter(owner)
                state = request(self.port, "GET", "/world/state", self.token)
                self.assertEqual(state[0], 200)
                self.assertEqual(state[1]["practice_pet"], learned["practice_pet"])
                with closing(sqlite3.connect(self.database)) as database:
                    self.assertEqual(
                        database.execute("SELECT quantity FROM global_bag WHERE character_id = ?", (owner,)).fetchall(),
                        [(1,)],
                    )

    def test_companion_dismissal_survives_profile_switch_for_second_role(self):
        """Restore each role's own companion only in the matching profile."""
        from pwm.game.local_campaign import COMPANION

        scout, shoal = "field-scout", "shoal-guide"
        with self.serve():
            owner, second = (self.create(name) for name in ("Meadow Scout", "Meadow Guide"))
            for role in (owner, second):
                self.enter(role)
                self.command("talk", "lab-guide")
                self.command("claim_companion", scout)
            scout_active = self.command("summon_companion", scout)["companion"]
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute(
                    """
                    UPDATE campaign_state
                    SET state = json_set(json_remove(state, '$.companion_activations'),
                                         '$.companion_active', json('true'))
                    WHERE character_id = ?
                """,
                    (second,),
                )

        shoal_profile = patch("pwm.game.local_campaign.COMPANION", COMPANION | {"id": shoal})
        with shoal_profile, self.serve():
            unclaimed = COMPANION | {"id": shoal, "claimable": True, "owned": False, "active": False}
            self.assertEqual(self.enter(second)["companion"], unclaimed)
            self.assertEqual(self.command("summon_companion", shoal, status=409), {"error": "companion_not_owned"})
            self.assertEqual(self.enter(second)["companion"], unclaimed)
            self.command("claim_companion", shoal)
            self.command("summon_companion", shoal)
            self.assertEqual(self.enter(owner)["companion"], unclaimed)
            self.command("claim_companion", shoal)
            shoal_active = self.command("summon_companion", shoal)["companion"]
            self.assertEqual(self.enter(second)["companion"], shoal_active)
            dismissed = self.command("dismiss_companion", shoal)["companion"]
            self.assertEqual(dismissed, shoal_active | {"active": False})

        with self.serve():
            self.assertEqual(self.enter(second)["companion"], scout_active)
            self.assertEqual(self.enter(owner)["companion"], scout_active | {"active": False})

        with shoal_profile, self.serve():
            self.assertEqual(self.enter(owner)["companion"], shoal_active)
            self.assertEqual(self.enter(second)["companion"], dismissed)
            self.assertEqual(self.command("summon_companion", shoal)["companion"], shoal_active)

    def test_saved_companion_skill_only_applies_to_its_original_profile(self):
        """Keep a learned skill dormant for a different configured companion."""
        from pwm.game.local_campaign import COMPANION

        with self.serve():
            owner = self.create("Profile Reader")
            self.enter(owner)
            self.command("talk", "lab-guide")
            self.command("claim_companion", "field-scout")
            self.command("summon_companion", "field-scout")
            self.walk(1, 2, 3, 4)
            self.command("travel", "field-path")
            self.command("buy", "fern-fieldbook")
            learned = self.command("learn_companion_skill", "fern-fieldbook")["companion_progress"]
            self.assertEqual(learned["gather_reach"], 2)

        with patch("pwm.game.local_campaign.COMPANION", COMPANION | {"id": "shoal-guide"}), self.serve():
            self.enter(owner)
            self.command("claim_companion", "shoal-guide")
            switched = self.command("summon_companion", "shoal-guide")
            self.assertEqual(switched["companion"]["id"], "shoal-guide")
            self.assertEqual(switched["companion_progress"], {"rank": 1, "gather_reach": 1})
            self.assertEqual(self.command("gather", "reed-bank", status=409), {"error": "node_out_of_range"})

        with self.serve():
            self.assertEqual(self.enter(owner)["companion_progress"], learned)
            self.assertEqual(self.command("gather", "reed-bank")["items"]["reed"], 1)

    def test_companion_training_ranks_are_independent_by_profile_and_role(self):
        """Keep earned and legacy ranks on their own companions across restarts."""
        from pwm.game.local_campaign import COMPANION

        scout, shoal = "field-scout", "shoal-guide"
        first = {"rank": 1, "gather_reach": 1}
        second = {"rank": 2, "gather_reach": 2}
        with self.serve():
            owner, legacy = (self.create(name) for name in ("Profile Trainer", "Legacy Trainer"))
            self.enter(legacy)
            self.command("talk", "lab-guide")
            self.command("claim_companion", scout)
            self.command("summon_companion", scout)
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute(
                    """
                    UPDATE campaign_state SET state = json_set(state, '$.companion_rank', 2)
                    WHERE character_id = ?
                """,
                    (legacy,),
                )

            self.enter(owner)
            self.command("talk", "lab-guide")
            self.command("claim_companion", scout)
            self.command("summon_companion", scout)
            self.walk(1, 2, 3, 4)
            self.command("travel", "field-path")
            for attempt in range(2):
                if attempt:
                    self.now += 8
                self.walk(1, 2)
                self.command("use_skill", "field-mote", skill="spark")
                self.walk(3)
                self.command("use_skill", "field-mote", skill="strike")
                self.walk(2, 1, 0)
            trained = self.command("train_companion", scout)
            self.assertEqual(trained["companion_progress"], second)
            self.assertEqual(trained["items"]["fiber"], 1)

        shoal_profile = patch("pwm.game.local_campaign.COMPANION", COMPANION | {"id": shoal})
        with shoal_profile, self.serve():
            for role in (legacy, owner):
                self.enter(role)
                self.command("claim_companion", shoal)
                self.assertEqual(self.command("summon_companion", shoal)["companion_progress"], first)
            self.assertEqual(self.command("gather", "reed-bank", status=409), {"error": "node_out_of_range"})
            trained = self.command("train_companion", shoal, key="train-shoal")
            self.assertEqual(trained["companion_progress"], second)
            self.assertNotIn("fiber", trained["items"])
            self.assertEqual(self.command("gather", "reed-bank")["items"]["reed"], 1)
            self.assertEqual(self.enter(legacy)["companion_progress"], first)

        with self.serve():
            self.assertEqual(self.enter(owner)["companion_progress"], second)
            self.assertEqual(self.enter(legacy)["companion_progress"], second)

        with shoal_profile, self.serve():
            before = self.enter(owner)
            self.assertEqual(before["companion_progress"], second)
            self.assertEqual(self.command("train_companion", shoal, key="train-shoal"), trained)
            self.assertEqual(self.command("train_companion", shoal, status=409), {"error": "companion_rank_cap"})
            self.assertEqual(self.enter(owner), before)
            self.assertEqual(self.enter(legacy)["companion_progress"], first)

    def test_companion_skill_slots_are_independent_across_profiles(self):
        """Learn a compatible skill while another profile's saved skill is dormant."""
        from pwm.game.local_campaign import COMPANION

        scout_skill = {"id": "fern-sense", "slot": "fieldcraft", "gather_reach_bonus": 1}
        with self.serve():
            owners = [self.create(name) for name in ("Profile Reader", "Legacy Reader")]
            for owner, skill in zip(owners, (scout_skill | {"companion_type": "field-scout"}, scout_skill)):
                self.enter(owner)
                self.command("talk", "lab-guide")
                self.command("claim_companion", "field-scout")
                self.command("summon_companion", "field-scout")
                self.walk(1, 2, 3, 4)
                self.command("travel", "field-path")
                self.command("buy", "shoal-fieldbook")
                with closing(sqlite3.connect(self.database)) as database, database:
                    database.execute(
                        """
                        UPDATE campaign_state SET state = json_set(state, '$.companion_skill', json(?))
                        WHERE character_id = ?
                    """,
                        (json.dumps(skill), owner),
                    )

        scout_progress = {"rank": 1, "gather_reach": 2, "skill": {"id": "fern-sense", "slot": "fieldcraft"}}
        shoal_progress = {"rank": 1, "gather_reach": 2, "skill": {"id": "shoal-sense", "slot": "fieldcraft"}}
        shoal_profile = patch("pwm.game.local_campaign.COMPANION", COMPANION | {"id": "shoal-guide"})
        with shoal_profile, self.serve():
            for owner in owners:
                with self.subTest(owner=owner):
                    self.enter(owner)
                    self.command("claim_companion", "shoal-guide")
                    before = self.command("summon_companion", "shoal-guide")
                    self.assertEqual(before["companion_progress"], {"rank": 1, "gather_reach": 1})
                    learned = self.command("learn_companion_skill", "shoal-fieldbook", key="learn-shoal")
                    self.assertEqual(learned["companion_progress"], shoal_progress)
                    self.assertNotIn("shoal-fieldbook", learned["items"])
                    self.assertEqual(
                        self.command("learn_companion_skill", "shoal-fieldbook", key="learn-shoal"), learned
                    )

        with self.serve():
            for owner in owners:
                self.assertEqual(self.enter(owner)["companion_progress"], scout_progress)
        with shoal_profile, self.serve():
            for owner in owners:
                self.assertEqual(self.enter(owner)["companion_progress"], shoal_progress)

    def test_companion_training_receipts_are_scoped_to_the_selected_role(self):
        """Keep training receipts and material spending separate for each role."""
        companion = "field-scout"
        key = "same-training-id"
        with self.serve():
            owner = self.create("Receipt Owner")
            other = self.create("Receipt Peer")
            for role in (owner, other):
                self.enter(role)
                self.command("talk", "lab-guide")
                self.command("claim_companion", companion)
                self.walk(1, 2, 3, 4)
                self.command("travel", "field-path")
                self.walk(1, 2)
                self.command("use_skill", "field-mote", skill="spark")
                self.walk(3)
                defeated = self.command("use_skill", "field-mote", skill="strike")
                self.assertEqual(defeated["items"]["fiber"], 1)

            self.enter(owner)
            self.command("summon_companion", companion)
            trained = self.command("train_companion", companion, key=key)
            self.assertEqual(trained["companion_progress"]["rank"], 2)
            self.assertNotIn("fiber", trained["items"])

            before = self.enter(other)
            self.assertEqual(before["companion_progress"]["rank"], 1)
            self.assertEqual(before["items"]["fiber"], 1)
            self.assertEqual(
                self.command("train_companion", companion, key=key, status=409), {"error": "companion_not_active"}
            )
            self.assertEqual(self.enter(other), before)

            self.command("summon_companion", companion)
            other_trained = self.command("train_companion", companion, key=key)
            self.assertEqual(other_trained["companion_progress"]["rank"], 2)
            self.assertNotIn("fiber", other_trained["items"])
            self.assertEqual(self.enter(other), other_trained)

            self.assertEqual(self.enter(owner), trained)
            self.assertEqual(self.command("train_companion", companion, key=key), trained)

    def test_story_to_vault_and_restart(self):
        with self.serve():
            avatar = self.create("Field Cartographer")
            state = self.enter(avatar)
            self.assertEqual(state["scene"], "lab-entry")
            self.command("accept", "field-study", status=409)
            self.command("accept", "vault-trial", status=409)
            field_reward = self.finish_field()
            state = self.reach_vault()
            self.assertEqual(state["instance"]["phase"], "entry")
            self.assertEqual([monster["id"] for monster in state["monsters"]], ["vault-sentinel"])
            self.walk(1, 2, 3)
            self.command("move", [4, 0, 0], status=409)
            self.command("use_skill", "vault-keeper", skill="spark", status=404)
            state = self.command("use_skill", "vault-sentinel", skill="strike")
            self.assertEqual(state["instance"]["phase"], "warden")
            self.walk(4)
            self.command("use_skill", "vault-keeper", skill="strike")
            state = self.command("use_skill", "vault-keeper", skill="strike")
            self.assertEqual(state["last_instance"]["status"], "cleared")
            self.walk(3, 2, 1, 0)
            self.command("travel", "vault-exit")
            self.walk(5, 4, 3, 2, 1, 0)
            self.command("travel", "entry-path")
            self.walk(3, 2)
            settled = self.command("turn_in", "vault-trial", key="vault-reward")
            self.assertGreaterEqual(settled["level"], 3)
            self.assertEqual(settled["quests"]["vault-trial"]["status"], "complete")

        with self.serve():
            reloaded = self.enter(avatar, "ES")
            for name in ("scene", "position", "coins", "items", "quests", "last_instance"):
                self.assertEqual(reloaded[name], settled[name], name)
            self.assertEqual(self.command("turn_in", "vault-trial", key="vault-reward"), settled)
            self.assertEqual(self.command("turn_in", "field-study", key="field-reward"), field_reward)
            self.command("turn_in", "vault-trial", status=409)

    def test_abandoned_field_log_can_be_taken_again_without_replaying_the_abandonment(self):
        """Restore the cancellation and preserve a later attempt against old requests."""
        with self.serve():
            avatar = self.create("Field Recorder")
            self.enter(avatar)
            self.command("talk", "lab-guide")
            self.command("accept", "field-log")
            self.command("accept", "field-log", status=409)
            self.command("accept", "field-study")
            self.walk(1, 2, 3, 4)
            self.command("travel", "field-path")
            self.walk(1)
            before = self.command("gather", "reed-bank")
            self.assertEqual(before["quests"]["field-log"]["progress"], [1])
            self.assertEqual(before["quests"]["field-study"]["progress"], [1, 0])
            self.command("abandon", "field-study", status=409)
            abandoned = self.command("abandon", "field-log", key="leave-first-log")
            self.assertEqual(abandoned["quests"], {"field-study": before["quests"]["field-study"]})
            for name in ("items", "xp", "coins", "position"):
                self.assertEqual(abandoned[name], before[name], name)

        with self.serve():
            self.assertEqual(self.enter(avatar), abandoned)
            self.walk(0)
            self.command("travel", "entry-path")
            self.walk(3, 2)
            retried = self.command("accept", "field-log")
            self.assertEqual(retried["quests"]["field-log"], {"status": "active", "progress": [0]})
            self.assertEqual(self.command("turn_in", "field-log", status=409), {"error": "quest_incomplete"})
            self.walk(3, 4)
            revisited = self.command("travel", "field-path")
            self.assertEqual(revisited["quests"]["field-log"]["progress"], [1])
            self.assertEqual(self.command("abandon", "field-log", key="leave-first-log"), abandoned)
            self.assertEqual(self.enter(avatar), revisited)
            self.command("travel", "entry-path")
            self.walk(3, 2)
            settled = self.command("turn_in", "field-log", key="field-log-reward")
            self.assertEqual(settled["quests"]["field-log"]["status"], "complete")
            self.assertEqual(settled["quests"]["field-study"], before["quests"]["field-study"])
            self.assertEqual((settled["xp"], settled["coins"], settled["items"]), (2, 6, {"tonic": 2}))
            self.command("abandon", "field-log", status=409)

        with self.serve():
            self.assertEqual(self.enter(avatar), settled)
            self.assertEqual(self.command("turn_in", "field-log", key="field-log-reward"), settled)
            self.command("turn_in", "field-log", status=409)

    def test_instance_timeout_survives_restart_and_a_new_instance_is_distinct(self):
        with self.serve():
            avatar = self.create("First")
            self.enter(avatar)
            self.finish_field()
            first = self.reach_vault()["instance"]
            other = self.create("Second")
            self.assertIsNone(self.enter(other)["instance"])
            resumed = self.enter(avatar)["instance"]
            self.assertEqual(resumed, first)

        self.now += 90
        with self.serve():
            expired = self.enter(avatar)
            self.assertEqual(expired["scene"], "lab-field")
            self.assertIsNone(expired["instance"])
            self.assertEqual(expired["last_instance"]["status"], "timeout")
            self.assertEqual(expired["last_instance"]["id"], first["id"])
            second = self.command("travel", "vault-gate")["instance"]
            self.assertNotEqual(second["id"], first["id"])
            state = self.command("travel", "vault-exit")
            self.assertEqual(state["last_instance"]["status"], "abandoned")
            self.assertIsNone(self.enter(other)["instance"])

    def test_world_revision_range_requests_and_respawn(self):
        with self.serve():
            avatar = self.create("Scout")
            status, bootstrap = request(self.port, "GET", "/bootstrap")
            self.assertEqual((status, bootstrap["resource_revision"]), (200, "lab-3"))
            status, catalog = request(self.port, "GET", "/world/catalog")
            self.assertEqual((status, catalog["revision"]), (200, "lab-3"))
            self.assertIn("lab-vault", catalog["scenes"])
            status, _ = request(
                self.port,
                "POST",
                "/world/enter",
                self.token,
                {"character_id": avatar, "locale": "EN", "resource_revision": "lab-2"},
            )
            self.assertEqual(status, 409)
            self.enter(avatar)
            self.command("move", [4, 0, 0], status=409)
            self.command("move", [1, 1, 0], status=400)
            self.command("move", [1, 0, 0], key="move-once")
            self.command("move", [2, 0, 0], key="move-once", status=409)
            self.command("move", [1, 0, 1], status=409)
            self.walk(2, 3, 4)
            self.command("travel", "field-path")
            purchased = self.command("buy", "tonic")
            self.assertEqual(purchased["items"]["tonic"], 2)
            self.command("use_skill", "field-mote", skill="spark", status=409)
            self.walk(1, 2, 3, 4, 5, 6)
            self.command("travel", "vault-gate", status=409)
            self.walk(5, 4, 3)
            for _ in range(6):
                state = self.command("wait")
            self.assertEqual(state["health"], 0)
            self.command("move", [2, 0, 0], status=409)
            recovered = self.command("respawn")
            self.assertEqual(recovered["scene"], "lab-entry")
            self.assertEqual(recovered["health"], recovered["max_health"])
            self.assertEqual(recovered["items"]["tonic"], 2)

    def test_expiry_during_action_and_defeat_in_vault(self):
        with self.serve():
            avatar = self.create("Vault Scout")
            self.enter(avatar)
            self.finish_field()
            first = self.reach_vault()["instance"]
            self.now += 60
            status, response = request(
                self.port,
                "POST",
                "/world/action",
                self.token,
                {
                    "character_id": avatar,
                    "request_id": "expired-move",
                    "action": "move",
                    "target": [1, 0, 0],
                },
            )
            self.assertEqual((status, response["event"]), (200, "instance_timeout"))
            state = response["campaign"]
            self.assertEqual(state["scene"], "lab-field")
            self.assertEqual(state["last_instance"], {"id": first["id"], "status": "timeout"})
            self.assertEqual(state["position"], [6, 0, 0])

            second = self.command("travel", "vault-gate")
            self.walk(1, 2)
            for _ in range((second["health"] + 1) // 2):
                state = self.command("wait")
            self.assertEqual(state["last_instance"], {"id": second["instance"]["id"], "status": "defeated"})
            self.assertEqual(state["health"], 0)
            respawned = self.command("respawn")
            self.assertEqual(respawned["scene"], "lab-entry")
            self.assertIsNone(respawned["instance"])

    def test_costume_dye_survives_retry_unequip_and_restart(self):
        """Keep the color on the unique costume and spend one dye per request."""
        indigo = {"item": "survey-coat", "color": "indigo"}
        ochre = {"item": "survey-coat", "color": "ochre"}
        with self.serve():
            avatar = self.create("Dye Explorer")
            self.enter(avatar)
            self.finish_field()
            self.walk(3, 4)
            self.command("travel", "field-path")
            self.command("buy", "survey-coat")
            self.assertEqual(self.command("buy", "survey-coat", status=409), {"error": "costume_already_owned"})
            for _ in range(3):
                self.command("buy", "clothing-dye")
            worn = self.command("equip", "survey-coat")
            self.assertEqual(worn["costume"], "survey-coat")
            self.assertEqual(worn["equipment"], "copper-tool")
            self.assertEqual(worn["items"]["clothing-dye"], 3)

            dyed = self.command("dye_costume", indigo, key="indigo-dye")
            self.assertEqual(dyed["costume_colors"], {"survey-coat": "indigo"})
            self.assertEqual(dyed["items"]["clothing-dye"], 2)
            self.assertEqual(self.command("dye_costume", indigo, key="indigo-dye"), dyed)
            recolored = self.command("dye_costume", ochre, key="ochre-dye")
            self.assertEqual(recolored["costume_colors"], {"survey-coat": "ochre"})
            self.assertEqual(recolored["items"]["clothing-dye"], 1)
            self.assertEqual(
                self.command("dye_costume", indigo, key="ochre-dye", status=409),
                {"error": "request_id_reused"},
            )
            taken_off = self.command("unequip_costume")
            self.assertNotIn("costume", taken_off)
            self.assertEqual(taken_off["costume_colors"], {"survey-coat": "ochre"})
            self.assertEqual(taken_off["equipment"], "copper-tool")

        with self.serve():
            self.assertEqual(self.enter(avatar), taken_off)
            self.assertEqual(self.command("dye_costume", indigo, key="indigo-dye"), dyed)
            restored = self.command("equip", "survey-coat")
            self.assertEqual(restored["costume_colors"], {"survey-coat": "ochre"})
            self.assertEqual(restored["items"]["clothing-dye"], 1)
            self.assertEqual(restored["items"]["survey-coat"], 1)
            self.assertEqual(restored["equipment"], "copper-tool")

    def test_costume_dye_rejects_invalid_targets_and_keeps_role_state_private(self):
        """Reject invalid or unavailable dye uses without altering saved state."""
        indigo = {"item": "survey-coat", "color": "indigo"}
        with self.serve():
            avatar = self.create("Dye Owner")
            other = self.create("Dye Observer")
            initial = self.enter(avatar)
            self.assertEqual(
                self.command("dye_costume", indigo, status=409),
                {"error": "costume_not_worn"},
            )
            self.assertEqual(self.enter(avatar), initial)
            self.walk(1, 2, 3, 4)
            self.command("travel", "field-path")
            self.command("buy", "survey-coat")
            before = self.command("equip", "survey-coat")
            self.assertEqual(
                self.command("dye_costume", indigo, status=409),
                {"error": "dye_item_required"},
            )
            self.assertEqual(self.enter(avatar), before)
            before = self.command("buy", "clothing-dye")
            for target, status, error in (
                ({"item": "copper-tool", "color": "indigo"}, 409, "costume_not_worn"),
                ({"item": "survey-coat", "color": "unknown"}, 409, "dye_color_unavailable"),
                ({"item": "survey-coat", "color": ["indigo"]}, 400, "invalid_target"),
            ):
                with self.subTest(target=target):
                    self.assertEqual(self.command("dye_costume", target, status=status), {"error": error})
                    self.assertEqual(self.enter(avatar), before)

            observer = self.enter(other)
            self.assertEqual(
                request(
                    self.port,
                    "POST",
                    "/world/action",
                    self.token,
                    {
                        "character_id": avatar,
                        "request_id": "wrong-role-dye",
                        "action": "dye_costume",
                        "target": indigo,
                    },
                ),
                (409, {"error": "enter_world_first"}),
            )
            self.assertEqual(self.enter(other), observer)
            self.assertEqual(self.enter(avatar), before)

            after = self.command("dye_costume", indigo)
            self.assertEqual(after["items"], {"tonic": 1, "survey-coat": 1})
            self.assertEqual(after["costume_colors"], {"survey-coat": "indigo"})
            self.assertNotIn("costume_colors", self.enter(other))

    def test_inventory_trade_and_resource_use(self):
        with self.serve():
            avatar = self.create("Trader")
            self.enter(avatar)
            self.command("buy", "tonic", status=404)
            self.walk(1, 2, 3, 4)
            self.command("travel", "field-path")
            bought = self.command("buy", "tonic")
            self.assertEqual(bought["coins"], 2)
            self.command("buy", "tonic", status=409)
            self.command("use_item", "tonic", status=409)
            self.walk(1)
            self.command("gather", "reed-bank")
            sold = self.command("sell", "reed")
            self.assertEqual(sold["coins"], 3)
            self.assertNotIn("reed", sold["items"])
            self.command("sell", "reed", status=409)
            self.walk(2)
            hurt = self.command("use_skill", "field-mote", skill="spark")
            self.assertLess(hurt["health"], hurt["max_health"])
            healed = self.command("use_item", "tonic")
            self.assertEqual(healed["health"], healed["max_health"])
            self.assertEqual(healed["items"]["tonic"], 1)
            self.assertEqual(self.command("wait")["energy"], hurt["energy"] + 1)

    def test_merchant_rejects_bulk_sales_with_invalid_catalog_prices(self):
        """Leave both owned items and coins intact when the price is invalid."""
        with self.serve():
            role = self.create("Price Tester")
            self.enter(role)
            self.walk(1, 2, 3, 4)
            self.command("travel", "field-path")
            before = self.command("buy", "tonic")
            self.assertEqual((before["items"]["tonic"], before["coins"]), (2, 2))
            target = {"item": "tonic", "quantity": 2}
            for price in (-5, True, "5"):
                items = CONTENT["items"] | {"tonic": CONTENT["items"]["tonic"] | {"sell": price}}
                with self.subTest(price=price), patch.dict(CONTENT, {"items": items}):
                    self.assertEqual(self.command("sell", target, status=409), {"error": "item_not_sellable"})
                    self.assertEqual(self.enter(role), before)

    def test_merchant_sells_part_of_one_stack_and_replays_its_receipt_after_restart(self):
        """Use the same merchant, wallet, and receipt for a partial stack sale."""
        single = {"item": "tonic", "quantity": 1}
        bulk = single | {"quantity": 2}
        with self.serve():
            role = self.create("Bulk Seller")
            self.enter(role)
            self.finish_field()
            self.walk(3, 4)
            self.command("travel", "field-path")
            self.command("buy", "tonic")
            self.command("buy", "tonic")
            before = self.command("sell", "tonic", key="legacy-sale")
            amount = before["items"]["tonic"]
            self.assertGreater(amount, 2)
            for value in (0, -1, True, 1.5):
                self.assertEqual(
                    self.command("sell", single | {"quantity": value}, status=400), {"error": "invalid_target"}
                )
            for invalid in (single | {"quantity": amount + 1}, {"item": "copper-tool", "quantity": 1}):
                self.assertEqual(self.command("sell", invalid, status=409), {"error": "item_not_sellable"})
            self.assertEqual(self.enter(role), before)

            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_bulk_sale_receipt BEFORE INSERT ON campaign_requests
                    WHEN NEW.request_id = 'bulk-sale' BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(self.command("sell", bulk, key="bulk-sale", status=503), {"error": "storage_unavailable"})
            self.assertEqual(self.enter(role), before)
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("DROP TRIGGER skip_bulk_sale_receipt")
            sold = self.command("sell", bulk, key="bulk-sale")
            self.assertEqual(sold["items"], before["items"] | {"tonic": amount - 2})
            self.assertEqual(sold["coins"], before["coins"] + 2)

        with self.serve():
            self.assertEqual(self.enter(role), sold)
            self.assertEqual(self.command("sell", {"quantity": 2, "item": "tonic"}, key="bulk-sale"), sold)
            self.assertEqual(self.command("sell", single, key="legacy-sale"), before)
            self.assertEqual(self.command("sell", single, key="bulk-sale", status=409), {"error": "request_id_reused"})
            self.assertEqual(self.enter(role), sold)

    def test_merchant_offer_opens_daily_and_sells_one_discounted_tonic_per_role(self):
        """Settle once per UTC window and keep prior receipts separate from the current quota."""
        path = "/world/state?include=merchant_offer"

        def storefront():
            """Read the selected role's offer during a visit to the merchant scene."""
            status, state = request(self.port, "GET", path, self.token)
            self.assertEqual(status, 200, state)
            self.assertIn("merchant_offer", state)
            return state["merchant_offer"]

        action = "buy_merchant_offer"
        offer_id = "morning-tonic"
        closed = {"error": "merchant_offer_closed"}
        exhausted = {"error": "merchant_offer_limit_reached"}
        published = {
            "id": offer_id,
            "npc": "field-merchant",
            "item": "tonic",
            "price": 2,
            "regular_price": 3,
            "open": False,
            "starts_at": 33_000,
            "ends_at": 33_420,
            "remaining": 1,
        }
        self.now = 32_999
        with self.serve():
            avatar = self.create("Morning Trader")
            self.enter(avatar)
            status, state = request(self.port, "GET", path, self.token)
            self.assertEqual(status, 200, state)
            self.assertNotIn("merchant_offer", state)
            self.walk(1, 2, 3, 4)
            arrival = self.command("travel", "field-path")
            self.assertEqual(request(self.port, "GET", "/world/state", self.token), (200, {"campaign": arrival}))
            self.assertEqual(storefront(), published)
            self.assertEqual(self.command(action, offer_id, status=409), closed)
            status, catalog = request(self.port, "GET", "/world/catalog")
            self.assertEqual(status, 200, catalog)
            self.assertEqual(catalog["items"]["tonic"]["buy"], 3)
            self.assertEqual(
                catalog["merchant_offer"],
                {
                    "id": offer_id,
                    "npc": "field-merchant",
                    "item": "tonic",
                    "price": 2,
                    "window": {"start_utc_second": 33_000, "duration_seconds": 420},
                },
            )

            self.now += 1
            opened = published | {"open": True}
            self.assertEqual(storefront(), opened)
            regular = self.command("buy", "tonic")
            self.assertEqual((regular["coins"], regular["items"]), (2, {"tonic": 2}))
            self.assertEqual(storefront(), opened)
            self.assertEqual(self.command(action, "unknown", status=404), {"error": "merchant_offer_not_found"})

            with closing(sqlite3.connect(self.database)) as database:
                database.execute("""
                    CREATE TRIGGER skip_offer_receipt BEFORE INSERT ON campaign_requests
                    WHEN NEW.request_id = 'morning-offer-first' BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(
                self.command(action, offer_id, key="morning-offer-first", status=503), {"error": "storage_unavailable"}
            )
            self.assertEqual(self.enter(avatar), regular)
            self.assertEqual(storefront(), opened)
            with closing(sqlite3.connect(self.database)) as database:
                database.execute("DROP TRIGGER skip_offer_receipt")

            discounted = self.command(action, offer_id, key="morning-offer-first")
            self.assertEqual((discounted["coins"], discounted["items"]), (0, {"tonic": 3}))
            self.assertEqual(storefront(), opened | {"remaining": 0})
            self.assertEqual(self.command(action, offer_id, status=409), exhausted)

            other = self.create("Other Trader")
            self.enter(other)
            self.assertEqual(self.command(action, offer_id, status=404), {"error": "npc_not_found"})
            self.walk(1, 2, 3, 4)
            self.command("travel", "field-path")
            self.assertEqual(storefront(), opened)
            separate = self.command(action, offer_id, key="morning-offer-first")
            self.assertEqual((separate["coins"], separate["items"]), (3, {"tonic": 2}))

        with self.serve():
            self.assertEqual(self.enter(avatar), discounted)
            self.assertEqual(storefront(), opened | {"remaining": 0})
            status, replay = request(
                self.port,
                "POST",
                "/world/action",
                self.token,
                {
                    "character_id": avatar,
                    "request_id": "morning-offer-first",
                    "action": action,
                    "target": offer_id,
                },
            )
            self.assertEqual((status, replay), (200, {"event": action, "campaign": discounted}))

            self.now = 33_420
            upcoming = published | {"starts_at": 119_400, "ends_at": 119_820}
            self.assertEqual(storefront(), upcoming)
            self.assertEqual(self.command(action, offer_id, status=409), closed)
            self.now = 119_399
            self.assertEqual(self.command(action, offer_id, status=409), closed)
            self.now += 1
            self.assertEqual(storefront(), upcoming | {"open": True})
            retry_key = "morning-offer-next"
            self.assertEqual(self.command(action, offer_id, key=retry_key, status=409), {"error": "insufficient_coins"})
            self.assertEqual(self.command(action, offer_id, key="morning-offer-first"), discounted)
            self.assertEqual(self.enter(avatar), discounted)
            self.assertEqual(storefront(), upcoming | {"open": True})
            self.command("sell", "tonic")
            self.command("sell", "tonic")
            renewed = self.command(action, offer_id, key=retry_key)
            self.assertEqual((renewed["coins"], renewed["items"]), (0, {"tonic": 2}))
            self.assertEqual(storefront()["remaining"], 0)

    def test_tutorial_recipe_must_be_learned_and_preserves_its_result_after_restart(self):
        """Learn and make one recipe using the selected role's coins and materials."""
        recipe = "reed-cord"
        with self.serve():
            maker = self.create("CordMaker")
            visitor = self.create("CordVisitor")
            initial = self.enter(maker)
            self.assertEqual(self.command("recipe_learn", recipe, status=409), {"error": "recipe_learning_locked"})
            self.assertEqual(self.enter(maker), initial)
            status, catalog = request(self.port, "GET", "/world/catalog")
            self.assertEqual(status, 200)
            self.assertEqual(
                catalog["recipes"][recipe],
                {
                    "learning_cost": 3,
                    "materials": {"reed": 1},
                    "item": "fiber",
                    "quantity": 1,
                },
            )
            self.command("talk", "lab-guide")
            self.walk(1, 2, 3)
            self.command("travel", "field-path")
            self.walk(1)
            harvested = self.command("gather", "reed-bank")
            self.assertEqual(self.command("recipe_make", recipe, status=409), {"error": "recipe_not_learned"})
            self.assertEqual(self.enter(maker), harvested)
            learned = self.command("recipe_learn", recipe, key="learn-cord")
            self.assertEqual(
                (learned["learned_recipes"], learned["coins"], learned["items"]),
                ([recipe], harvested["coins"] - 3, harvested["items"]),
            )
            self.assertEqual(self.command("recipe_learn", recipe, key="learn-cord"), learned)
            self.assertEqual(self.command("recipe_learn", recipe, status=409), {"error": "recipe_already_learned"})

        with self.serve():
            self.assertEqual(self.enter(maker), learned)
            made = self.command("recipe_make", recipe, key="make-cord")
            self.assertEqual((made["coins"], made["items"]), (learned["coins"], {"tonic": 1, "fiber": 1}))
            self.assertEqual(self.command("recipe_make", recipe, status=409), {"error": "recipe_materials_missing"})
            self.assertEqual(self.enter(maker), made)
            self.assertNotIn("learned_recipes", self.enter(visitor))
            self.command("talk", "lab-guide")
            self.walk(1, 2, 3)
            self.command("travel", "field-path")
            self.command("buy", "tonic")
            self.walk(1)
            other = self.command("gather", "reed-bank")
            self.assertEqual(
                self.command("recipe_learn", recipe, key="learn-cord", status=409), {"error": "insufficient_coins"}
            )
            self.assertEqual(
                self.command("recipe_make", recipe, key="make-cord", status=409), {"error": "recipe_not_learned"}
            )
            self.assertEqual(self.enter(visitor), other)

        with self.serve():
            self.assertEqual(self.enter(maker), made)
            self.assertEqual(self.command("recipe_make", recipe, key="make-cord"), made)

    def test_crafting_rejects_an_invalid_bag_limit_before_opening_the_server(self):
        """Reject explicit craft limits that cannot count item kinds."""
        for invalid in (None, True, 0, -1, "2"):
            with self.subTest(limit=invalid), patch.dict(CONTENT["craft_training"], bag_item_kinds=invalid):
                with self.assertRaisesRegex(ValueError, "bag_item_kinds"):
                    with LocalWorldServer(self.database, TEST_KEY, port=0):
                        pass

    @patch.dict(CONTENT["craft_training"], bag_item_kinds=2)
    def test_crafting_practice_unlocks_an_elixir_that_can_be_made_once_and_used(self):
        """Refuse an overflowing craft and persist successful crafts and their receipts."""
        recipe, item = "wayfarer-mix", "wayfarer-elixir"
        practice_key, elixir_key = "practice-craft", "make-elixir"

        def gather_again():
            """Return to the field and gather another reed."""
            self.command("travel", "entry-path")
            self.command("travel", "field-path")
            self.walk(1)
            return self.command("gather", "reed-bank")

        def make_elixir():
            """Return the raw response from the same elixir craft request."""
            with closing(HTTPConnection("127.0.0.1", self.port, timeout=5)) as connection:
                connection.request(
                    "POST",
                    "/world/action",
                    json.dumps(
                        {
                            "character_id": avatar,
                            "request_id": elixir_key,
                            "action": "recipe_make",
                            "target": recipe,
                        }
                    ),
                    {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
                )
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                return response.read()

        with self.serve():
            avatar = self.create("Field Mixer")
            self.enter(avatar)
            self.assertEqual(self.command("recipe_make", recipe, status=409), {"error": "recipe_rank_required"})
            self.walk(1, 2, 3)
            self.command("talk", "lab-guide")
            self.command("recipe_learn", "reed-cord")
            self.command("travel", "field-path")
            self.walk(1)
            self.command("gather", "reed-bank")
            gathered = gather_again()
            self.assertEqual(gathered["items"], {"tonic": 1, "reed": 2})
            self.assertEqual(
                self.command("recipe_make", "reed-cord", status=409, key=practice_key), {"error": "recipe_bag_full"}
            )
            self.assertEqual(self.enter(avatar), gathered)
            self.command("sell", "reed")
            trained = self.command("recipe_make", "reed-cord", key=practice_key)
            self.assertEqual(trained["craft"], {"rank": 2, "experience": 1})
            self.assertEqual(trained["items"], {"tonic": 1, "fiber": 1})

        with self.serve():
            self.assertEqual(self.enter(avatar), trained)
            self.assertEqual(self.command("recipe_make", "reed-cord", key=practice_key), trained)
            gather_again()
            stacked = self.command("recipe_make", "reed-cord")
            self.assertEqual(stacked["items"], {"tonic": 1, "fiber": 2})
            self.assertEqual(stacked["craft"], {"rank": 2, "experience": 2})
            self.assertEqual(
                self.command("recipe_make", recipe, status=409, key=elixir_key), {"error": "recipe_bag_full"}
            )
            self.assertEqual(self.enter(avatar), stacked)

        with self.serve():
            self.assertEqual(self.enter(avatar), stacked)
            self.command("sell", "fiber")
            receipt = make_elixir()
            made = json.loads(receipt)["campaign"]
            self.assertEqual(made["items"], {"tonic": 1, item: 1})
            self.assertEqual(made["craft"], stacked["craft"])
            self.assertEqual(make_elixir(), receipt)
            self.assertEqual(self.command("recipe_make", recipe, status=409), {"error": "recipe_materials_missing"})

        with self.serve():
            self.assertEqual(self.enter(avatar), made)
            self.assertEqual(make_elixir(), receipt)
            self.walk(2, 3)
            wounded = self.command("wait")
            self.assertLess(wounded["health"], wounded["max_health"])
            healed = self.command("use_item", item)
            self.assertEqual((healed["health"], healed["items"]), (wounded["max_health"], {"tonic": 1}))
            self.assertEqual(healed["craft"], stacked["craft"])

    def test_ranked_recipe_requires_learning_then_preserves_the_crafted_result(self):
        recipe, item = "wayfarer-mix", "wayfarer-elixir"
        guest_key = "g" * 40
        accounts = {"local": TEST_KEY, "guest": guest_key}
        entry = dict(CONTENT["recipes"][recipe], learning_cost=2)

        with patch.dict(CONTENT["recipes"], {recipe: entry}):
            with self.serve(accounts=accounts):
                maker = self.create("Ranked Maker")
                self.enter(maker)
                self.command("talk", "lab-guide")
                self.command("recipe_learn", "reed-cord")
                self.walk(1, 2, 3)
                self.command("travel", "field-path")
                self.walk(1)
                gathered = self.command("gather", "reed-bank")
                self.assertEqual(gathered["items"], {"tonic": 1, "reed": 1})
                self.assertEqual(self.command("recipe_make", recipe, status=409), {"error": "recipe_not_learned"})
                learned = self.command("recipe_learn", recipe, key="learn-mix")
                self.assertEqual(learned["learned_recipes"], ["reed-cord", recipe])
                self.assertEqual(learned["coins"], gathered["coins"] - entry["learning_cost"])
                self.assertEqual(learned["items"], gathered["items"])
                self.assertEqual(
                    self.command("recipe_make", recipe, status=409, key="make-mix"), {"error": "recipe_rank_required"}
                )
                self.assertEqual(self.enter(maker), learned)
                trained = self.command("recipe_make", "reed-cord")
                self.assertEqual(trained["craft"], {"rank": 2, "experience": 1})
                self.assertEqual(trained["items"], {"tonic": 1, "fiber": 1})

            with self.serve(accounts=accounts):
                self.assertEqual(self.enter(maker), trained)
                self.assertEqual(self.command("recipe_learn", recipe, key="learn-mix"), learned)
                self.assertEqual(self.enter(maker), trained)
                made = self.command("recipe_make", recipe, key="make-mix")
                self.assertEqual(made["items"], {"tonic": 1, item: 1})
                self.assertEqual((made["coins"], made["craft"]), (trained["coins"], trained["craft"]))
                self.assertEqual(self.command("recipe_make", recipe, status=409), {"error": "recipe_materials_missing"})

            with self.serve(accounts=accounts):
                self.assertEqual(self.enter(maker), made)
                self.assertEqual(self.command("recipe_make", recipe, key="make-mix"), made)
                status, session = request(self.port, "POST", "/session", guest_key)
                self.assertEqual(status, 201)
                self.token = session["token"]
                guest = self.create("Ranked Guest")
                state = self.enter(guest)
                self.assertNotIn("learned_recipes", state)
                self.assertEqual(
                    self.command("recipe_make", recipe, status=409, key="make-mix"), {"error": "recipe_not_learned"}
                )
                self.assertEqual(self.enter(guest), state)

    def test_failed_command_receipt_rolls_back_the_game_state(self):
        with self.serve():
            avatar = self.create("Keeper")
            self.enter(avatar)
            self.walk(1, 2, 3, 4)
            self.command("travel", "field-path")
            self.walk(1)
            with closing(sqlite3.connect(self.database, isolation_level=None)) as database:
                database.execute("""
                    CREATE TRIGGER reject_receipt BEFORE INSERT ON campaign_requests
                    WHEN NEW.request_id = 'gather-retry'
                    BEGIN SELECT RAISE(ABORT, 'fixture rejects receipt'); END
                """)
                self.command("gather", "reed-bank", key="gather-retry", status=503)
                state = self.enter(avatar)
                self.assertNotIn("reed", state["items"])
                self.assertTrue(state["nodes"][0]["available"])
                database.execute("DROP TRIGGER reject_receipt")

            state = self.command("gather", "reed-bank", key="gather-retry")
            self.assertEqual(state["items"]["reed"], 1)
            self.assertEqual(self.command("gather", "reed-bank", key="gather-retry"), state)

    def test_consumable_rolls_back_if_its_receipt_is_not_written(self):
        """Keep the tonic and health until the result can be recorded once."""
        with self.serve():
            avatar = self.create("Patient")
            self.enter(avatar)
            self.walk(1, 2, 3, 4)
            self.command("travel", "field-path")
            self.command("buy", "tonic")
            self.walk(1, 2, 3)
            for _ in range(4):
                before = self.command("wait")
            self.assertEqual((before["health"], before["items"]["tonic"]), (4, 2))
            with closing(sqlite3.connect(self.database, isolation_level=None)) as database:
                database.execute("""
                    CREATE TRIGGER ignore_tonic_receipt BEFORE INSERT ON campaign_requests
                    WHEN NEW.request_id = 'use-tonic-once'
                    BEGIN SELECT RAISE(IGNORE); END
                """)
                refused = self.command("use_item", "tonic", key="use-tonic-once", status=503)
                self.assertEqual(refused, {"error": "storage_unavailable"})
                self.assertEqual(self.enter(avatar), before)
                database.execute("DROP TRIGGER ignore_tonic_receipt")

        with self.serve():
            self.assertEqual(self.enter(avatar), before)
            after = self.command("use_item", "tonic", key="use-tonic-once")
            self.assertEqual((after["health"], after["items"]["tonic"]), (9, 1))

        with self.serve():
            self.assertEqual(self.enter(avatar), after)
            self.assertEqual(self.command("use_item", "tonic", key="use-tonic-once"), after)
            self.assertEqual(self.enter(avatar), after)

    def test_action_session_scope_and_input_validation(self):
        with self.serve():
            avatar = self.create("First")
            other = self.create("Second")
            self.enter(avatar)
            for identity, token, result in ((other, self.token, 409), (avatar, None, 401)):
                with self.subTest(identity=identity):
                    status, _ = request(
                        self.port,
                        "POST",
                        "/world/action",
                        token,
                        {
                            "character_id": identity,
                            "request_id": "scope",
                            "action": "move",
                            "target": [1, 0, 0],
                        },
                    )
                    self.assertEqual(status, result)
            for action, target, key in (
                ("move", [True, 0, 0], "key"),
                ("talk", "lab-guide", "bad key"),
                ("unknown", "lab-guide", "key"),
            ):
                with self.subTest(action=action, key=key):
                    self.command(action, target, key=key, status=400)
            first = self.command("move", [1, 0, 0], key="same")
            self.assertEqual(self.enter(other)["position"], [0, 0, 0])
            self.command("move", [0, 0, 1], key="same")
            self.assertEqual(self.enter(avatar)["position"], first["position"])

    def test_walking_across_region_boundary_changes_landmark_access_after_restart(self):
        """Use accepted tile movement and the visible NPC list for an authored region."""
        field = CONTENT["scenes"]["lab-field"]
        landmark = "test-waypost"
        boundary = {"x": 3, "west": "meadow", "east": "orchard", "landmarks": {landmark: "orchard"}}
        scenes = CONTENT["scenes"] | {
            "lab-field": field | {"region_boundary": boundary, "npcs": field["npcs"] | {landmark: [3, 0]}}
        }
        with patch.dict(CONTENT, {"scenes": scenes}), self.serve():
            role = self.create("Region Walker")
            self.enter(role)
            self.walk(1, 2, 3, 4)
            start = self.command("travel", "field-path")
            self.assertEqual(start["region"], "meadow")
            self.walk(1, 2)
            before = self.command("move", [2, 0, 1])
            self.assertEqual(self.command("move", [3, 0, 1], status=409), {"error": "blocked_position"})
            self.assertEqual(self.enter(role), before)
            self.command("move", [2, 0, 0])
            self.assertEqual(self.command("move", [4, 0, 0], status=409), {"error": "step_too_far"})
            self.assertEqual(self.command("talk", landmark, status=404), {"error": "npc_not_found"})
            east = self.command("move", [3, 0, 0])
            self.assertEqual((east["scene"], east["position"], east["region"]), ("lab-field", [3, 0, 0], "orchard"))
            self.assertIn({"id": landmark, "position": [3, 0, 0]}, east["npcs"])
            east = self.command("talk", landmark)

        with patch.dict(CONTENT, {"scenes": scenes}), self.serve():
            self.assertEqual(self.enter(role), east)
            west = self.command("move", [2, 0, 0])
            self.assertEqual(west["region"], "meadow")
            self.assertNotIn(landmark, {npc["id"] for npc in west["npcs"]})

        with self.serve():
            restored = self.enter(role)
            self.assertEqual(restored["position"], [2, 0, 0])
            self.assertNotIn("region", restored)

    def test_regional_landmark_hides_saved_dialogue_and_prompt_after_profile_change(self):
        """Hide a now-inaccessible conversation without changing historical receipts."""
        timing = {"command": "signal-ready", "duration_seconds": 9}
        with self.serve(story_timing=timing):
            role = self.create("Regional Reader")
            self.enter(role)
            self.open_note_dialogue()
            original = self.command("dialogue_choose", "take-note", key="old-prompt")
            self.assertEqual(original["dialogue"]["npc"], "trail-keeper")
            self.assertIn("story_prompt", original)

        field = CONTENT["scenes"]["lab-field"]
        boundary = {"x": 1, "west": "meadow", "east": "orchard", "landmarks": {"trail-keeper": "orchard"}}
        scenes = CONTENT["scenes"] | {"lab-field": field | {"region_boundary": boundary}}
        with patch.dict(CONTENT, {"scenes": scenes}), self.serve(story_timing=timing):
            restored = self.enter(role)
            self.assertEqual(restored["region"], "meadow")
            status, state = request(self.port, "GET", "/world/state", self.token)
            self.assertEqual(status, 200)
            for view in (restored, state["campaign"]):
                self.assertNotIn("trail-keeper", {npc["id"] for npc in view["npcs"]})
                self.assertNotIn("dialogue", view)
                self.assertNotIn("story_prompt", view)
            self.assertEqual(self.command("talk", "trail-keeper", status=404), {"error": "npc_not_found"})
            self.assertEqual(self.command("dialogue_choose", "leave", status=404), {"error": "npc_not_found"})
            self.assertEqual(self.command("dialogue_choose", "take-note", key="old-prompt"), original)
            east = self.command("move", [1, 0, 0])
            self.assertEqual(east["region"], "orchard")
            self.assertEqual(east["dialogue"], original["dialogue"])
            self.assertEqual(east["story_prompt"], original["story_prompt"])

    def test_authored_flight_follows_destination_policy_across_restart(self):
        """Keep flight through an allowed portal and clear it at a grounded destination."""
        with self.serve():
            avatar = self.create("Meadow Traveller")
            ground = self.enter(avatar)
            started = self.command("takeoff", key="first-takeoff")
            self.assertEqual((ground["movement_mode"], started["movement_mode"]), ("ground", "flight"))
            self.assertEqual(started["position"], ground["position"])
            self.assertEqual(self.command("takeoff", status=409), {"error": "already_flying"})
            self.assertEqual(self.command("move", [0, 1, 0], status=400), {"error": "invalid_position"})
            self.walk(1)
            self.assertEqual(self.command("move", [1, 0, 1], status=409), {"error": "blocked_position"})
            landed = self.command("land")
            self.assertEqual((landed["movement_mode"], landed["position"]), ("ground", [1, 0, 0]))
            self.assertNotIn("landing_deadline", landed)
            self.assertEqual(self.command("land", status=409), {"error": "not_flying"})
            self.assertEqual(self.command("takeoff", key="first-takeoff"), started)
            self.assertEqual(self.enter(avatar), landed)
            self.command("takeoff")
            self.walk(2, 3)
            field = self.command("travel", "field-path")
            self.assertEqual(
                (field["scene"], field["position"], field["movement_mode"]), ("lab-field", [0, 0, 0], "flight")
            )

        with self.serve():
            self.assertEqual(self.enter(avatar), field)
            self.walk(1)
            self.command("move", [1, 0, 1])
            overlook = self.command("travel", "overlook-path")
            self.assertEqual(
                (overlook["scene"], overlook["position"], overlook["movement_mode"]),
                ("lab-overlook", [0, 0, 0], "ground"),
            )
            self.assertEqual(self.command("takeoff", status=409), {"error": "flight_unavailable"})
            self.assertEqual(self.enter(avatar), overlook)

        with self.serve():
            self.assertEqual(self.enter(avatar), overlook)
            returned = self.command("travel", "overlook-return")
            self.assertEqual(
                (returned["scene"], returned["position"], returned["movement_mode"]), ("lab-field", [1, 0, 2], "ground")
            )
            self.assertEqual(self.command("takeoff")["movement_mode"], "flight")

    def test_delayed_landing_can_be_cancelled_and_finishes_once_after_restart(self):
        """Keep the flight and both action receipts through reconnects."""
        with patch.dict(CONTENT["scenes"]["lab-entry"], landing_delay_seconds=4):
            with self.serve():
                avatar = self.create("Landing Traveller")
                self.enter(avatar)
                flying = self.command("takeoff")
                first = self.command("land", key="first-landing")
                self.assertEqual(first["movement_mode"], "flight")
                self.assertEqual(first["landing_deadline"], self.now + 4)
                self.assertEqual(first["position"], flying["position"])
                self.assertEqual(self.command("land", status=409), {"error": "landing_pending"})

            self.now += 3
            with self.serve():
                self.assertEqual(self.enter(avatar), first)
                cancelled = self.command("cancel_landing", key="cancel-first")
                self.assertEqual(cancelled["movement_mode"], "flight")
                self.assertNotIn("landing_deadline", cancelled)
                self.now = first["landing_deadline"]
                self.assertEqual(self.enter(avatar), cancelled)
                second = self.command("land", key="second-landing")
                self.assertEqual(self.command("cancel_landing", key="cancel-first"), cancelled)
                self.assertEqual(self.command("land", key="first-landing"), first)
                self.assertEqual(self.enter(avatar), second)

            self.now = second["landing_deadline"]
            with self.serve():
                self.assertEqual(self.enter(avatar)["movement_mode"], "ground")
                grounded = self.enter(avatar)
                self.assertEqual(grounded["state_version"], second["state_version"] + 1)
                self.assertEqual(grounded["position"], second["position"])
                self.assertNotIn("landing_deadline", grounded)
                self.assertEqual(self.command("cancel_landing", status=409), {"error": "landing_not_pending"})
                self.assertEqual(self.command("land", key="second-landing"), second)
                self.assertEqual(self.enter(avatar), grounded)

    def test_delayed_landing_is_cleared_on_scene_change(self):
        """Keep the flight through a portal without carrying its old deadline."""
        with patch.dict(CONTENT["scenes"]["lab-entry"], landing_delay_seconds=4), self.serve():
            avatar = self.create("Portal Traveller")
            self.enter(avatar)
            self.command("talk", "lab-guide")
            self.walk(1, 2, 3)
            self.command("takeoff")
            pending = self.command("land")
            field = self.command("travel", "field-path")
            self.assertEqual((field["scene"], field["movement_mode"]), ("lab-field", "flight"))
            self.assertNotIn("landing_deadline", field)
            self.now = pending["landing_deadline"]
            self.assertEqual(self.enter(avatar), field)

    def test_saved_flight_is_discarded_when_an_authored_scene_no_longer_allows_it(self):
        """Persist the grounded state when a profile disables an active flight."""
        with self.serve():
            avatar = self.create("Return Traveller")
            self.enter(avatar)
            self.assertEqual(self.command("takeoff")["movement_mode"], "flight")

        with patch.dict(CONTENT["scenes"]["lab-entry"], allow_flight=False), self.serve():
            grounded = self.enter(avatar)
            self.assertEqual(grounded["movement_mode"], "ground")
            self.assertEqual(self.command("takeoff", status=409), {"error": "flight_unavailable"})
            self.assertEqual(self.enter(avatar), grounded)

        with self.serve():
            self.assertEqual(self.enter(avatar)["movement_mode"], "ground")

    def test_teleport_keeps_objects_in_the_same_scene(self):
        with self.serve():
            avatar = self.create("Field Surveyor")
            self.enter(avatar)
            self.command("travel", "field-path", status=409)
            self.walk(1, 2, 3, 4)
            state = self.command("travel", "field-path")
            self.assertEqual((state["scene"], state["position"]), ("lab-field", [0, 0, 0]))

            self.walk(1)
            self.command("gather", "reed-bank")
            self.walk(2)
            before = self.command("use_skill", "field-mote", skill="spark")
            shifted = self.command("travel", "field-shift", key="shift-once")
            self.assertEqual((shifted["scene"], shifted["position"]), ("lab-field", [4, 0, 2]))
            self.assertEqual(shifted["monsters"], before["monsters"])
            self.assertEqual(shifted["nodes"], before["nodes"])
            self.assertFalse(shifted["nodes"][0]["available"])
            self.assertEqual(self.command("travel", "field-shift", key="shift-once"), shifted)
            returned = self.command("travel", "field-recall")
            self.assertEqual(returned["position"], [1, 0, 0])
            self.assertEqual(returned["monsters"], before["monsters"])
            self.assertEqual(self.command("travel", "field-shift", key="shift-once"), shifted)
            self.assertEqual(self.enter(avatar)["position"], returned["position"])
            state = self.command("travel", "entry-path")
            self.assertEqual((state["scene"], state["position"]), ("lab-entry", [4, 0, 0]))

    def test_instance_teleport_and_exit_use_the_selected_entrance(self):
        with self.serve():
            avatar = self.create("Vault Surveyor")
            self.enter(avatar)
            self.finish_field()
            self.command("accept", "vault-trial")
            self.walk(1, 0)
            for z in (1, 2):
                self.command("move", [0, 0, z])
            state = self.command("travel", "study-gate")
            instance = state["instance"]
            self.assertEqual((state["scene"], state["position"]), ("lab-vault", [0, 0, 0]))
            self.assertEqual(instance["return_to"], {"scene": "lab-entry", "position": [0, 0, 2]})
            self.assertEqual(self.command("travel", "vault-lift", status=409)["error"], "blocked_position")

            self.walk(1, 2)
            self.command("use_skill", "vault-sentinel", skill="strike")
            self.walk(1, 0)
            lifted = self.command("travel", "vault-lift")
            self.assertEqual(lifted["position"], [4, 0, 0])
            self.assertEqual(lifted["instance"]["id"], instance["id"])
            damaged = self.command("use_skill", "vault-keeper", skill="strike")
            state = self.command("travel", "vault-descent")
            self.assertEqual(state["monsters"], damaged["monsters"])
            self.assertEqual(state["instance"]["phase"], "warden")
            self.assertEqual(state["instance"]["deadline"], instance["deadline"])

        self.now += 5
        with self.serve():
            restored = self.enter(avatar, "ES")
            self.assertEqual(restored["position"], [0, 0, 0])
            self.assertEqual(restored["instance"]["id"], instance["id"])
            self.assertEqual(restored["instance"]["remaining"], instance["remaining"] - 5)
            self.assertEqual(restored["monsters"], damaged["monsters"])
            self.command("travel", "vault-lift")
            self.command("use_skill", "vault-keeper", skill="strike")
            self.command("travel", "vault-descent")
            exit_state = self.command("travel", "vault-exit", key="return-once")
            self.assertEqual((exit_state["scene"], exit_state["position"]), ("lab-entry", [0, 0, 2]))
            self.assertIsNone(exit_state["instance"])
            self.assertEqual(exit_state["last_instance"], {"id": instance["id"], "status": "cleared"})
            self.assertEqual(self.command("travel", "vault-exit", key="return-once"), exit_state)

    def test_annex_exit_timeout_and_reentry(self):
        with self.serve():
            avatar = self.create("Annex Visitor")
            self.enter(avatar)
            for z in (1, 2, 3, 4):
                self.command("move", [0, 0, z])
            self.assertEqual(self.command("travel", "annex-gate", status=409)["error"], "portal_locked")
            for z in (3, 2, 1, 0):
                self.command("move", [0, 0, z])
            self.command("talk", "lab-guide")
            for z in (1, 2, 3, 4):
                self.command("move", [0, 0, z])
            entered = self.command("travel", "annex-gate")
            first = entered["instance"]
            self.assertEqual(entered["scene"], "lab-annex")
            self.assertEqual(first["phase"], "warden")
            self.assertEqual(first["remaining"], 35)
            self.assertEqual(first["return_to"], {"scene": "lab-entry", "position": [0, 0, 4]})
            left = self.command("travel", "annex-exit", key="leave-first-instance")
            self.assertEqual((left["scene"], left["position"]), ("lab-entry", [0, 0, 4]))
            self.assertEqual(left["last_instance"], {"id": first["id"], "status": "abandoned"})
            second = self.command("travel", "annex-gate")["instance"]
            self.assertNotEqual(second["id"], first["id"])
            self.assertEqual(self.command("travel", "annex-exit", key="leave-first-instance"), left)
            self.assertEqual(self.enter(avatar)["instance"]["id"], second["id"])

        self.now += 35
        with self.serve():
            expired = self.enter(avatar)
            self.assertEqual((expired["scene"], expired["position"]), ("lab-entry", [0, 0, 4]))
            self.assertIsNone(expired["instance"])
            self.assertEqual(expired["last_instance"], {"id": second["id"], "status": "timeout"})
            third = self.command("travel", "annex-gate")["instance"]
            self.assertNotIn(third["id"], {first["id"], second["id"]})
            self.walk(1)
            cleared = self.command("use_skill", "annex-guard", skill="strike")
            self.assertEqual(cleared["last_instance"], {"id": third["id"], "status": "cleared"})
            returned = self.command("travel", "annex-exit")
            self.assertEqual((returned["scene"], returned["position"]), ("lab-entry", [0, 0, 4]))

    def test_replaying_entry_at_deadline_persists_timeout_and_rejects_delayed_exit(self):
        with self.serve():
            avatar = self.create("Returning Explorer")
            self.enter(avatar)
            self.command("talk", "lab-guide")
            for z in range(1, 5):
                self.command("move", [0, 0, z])
            entered = self.command("travel", "annex-gate", key="old-entry")
            first = entered["instance"]
            self.now = first["deadline"]

            repeated = self.command("travel", "annex-gate", key="old-entry")
            self.assertEqual(repeated, entered)
            with closing(sqlite3.connect(self.database)) as database:
                row = database.execute("SELECT state FROM campaign_state WHERE character_id = ?", (avatar,)).fetchone()
                state = json.loads(row[0])
            self.assertIsNone(state["instance"])
            self.assertEqual(state["last_instance"], {"id": first["id"], "status": "timeout"})

            status, state = request(self.port, "GET", "/world/state", self.token)
            self.assertEqual(status, 200, state)
            current = state["campaign"]
            self.assertEqual(current["scene"], "lab-entry")
            self.assertGreater(current["state_version"], entered["state_version"])
            newer = self.command("travel", "annex-gate", state_version=current["state_version"])
            self.assertNotEqual(newer["instance"]["id"], first["id"])

            delayed = self.command(
                "travel",
                "annex-exit",
                key="delayed-exit",
                state_version=entered["state_version"],
                status=409,
            )
            self.assertEqual(delayed["error"], "stale_world_state")
            status, state = request(self.port, "GET", "/world/state", self.token)
            self.assertEqual(status, 200, state)
            self.assertEqual(state["campaign"], newer)
            for version in (None, True, -1, 2**63, [], "1"):
                with self.subTest(version=version):
                    self.assertEqual(
                        self.command("travel", "annex-exit", state_version=version, status=400)["error"],
                        "invalid_state_version",
                    )

        with self.serve():
            restored = self.enter(avatar)
            self.assertEqual(restored, newer)
            left = self.command("travel", "annex-exit", key="delayed-exit", state_version=newer["state_version"])
            self.assertEqual(left["last_instance"], {"id": newer["instance"]["id"], "status": "abandoned"})
            self.assertEqual(left["state_version"], newer["state_version"] + 1)

    def test_existing_instance_without_a_saved_entrance_uses_the_old_exit(self):
        with self.serve():
            avatar = self.create("Earlier Save")
            self.enter(avatar)
            self.finish_field()
            previous = self.reach_vault()["instance"]
            self.assertIn("return_to", previous)
        with closing(sqlite3.connect(self.database, isolation_level=None)) as database:
            row = database.execute("SELECT state FROM campaign_state WHERE character_id = ?", (avatar,)).fetchone()
            state = json.loads(row[0])
            del state["instance"]["return_to"]
            del state["state_version"]
            database.execute("UPDATE campaign_state SET state = ? WHERE character_id = ?", (json.dumps(state), avatar))
        with self.serve():
            restored = self.enter(avatar)
            self.assertEqual(restored["state_version"], 0)
            self.assertEqual(restored["instance"]["id"], previous["id"])
            returned = self.command("travel", "vault-exit")
            self.assertEqual(returned["state_version"], 1)
            self.assertEqual((returned["scene"], returned["position"]), ("lab-field", [6, 0, 0]))

    def test_learning_a_tutorial_skill_unlocks_casting_and_binding_after_restart(self):
        """Keep the new skill locked until this role buys it after meeting the guide."""
        with self.serve():
            avatar = self.create("New Apprentice")
            self.enter(avatar)
            binding = {"slot": 1, "skill": "pulse"}
            use = {"slot": 1, "monster": "field-mote"}
            self.assertEqual(self.command("skill_learn", "pulse", status=409), {"error": "skill_learning_locked"})
            self.assertEqual(self.command("skill_assign", binding, status=409), {"error": "skill_not_learned"})
            self.assertEqual(self.command("skill_assign", {"slot": 2, "skill": "strike"})["skill_bar"][1], "strike")
            self.walk(1, 2, 3)
            self.command("travel", "field-path")
            self.walk(1, 2)
            self.assertEqual(
                self.command("use_skill", "field-mote", skill="pulse", status=409), {"error": "skill_not_learned"}
            )
            self.walk(1, 0)
            self.command("travel", "entry-path")
            self.walk(3)
            self.command("talk", "lab-guide")
            learned = self.command("skill_learn", "pulse", key="learn-pulse")
            self.assertEqual((learned["learned_skills"], learned["coins"]), (["pulse"], 3))
            self.assertEqual(self.command("skill_learn", "pulse", status=409), {"error": "skill_already_learned"})
            self.command("skill_assign", binding)
            self.command("travel", "field-path")
            self.walk(1, 2)
            cast = self.command("skill_use", use)
            self.assertEqual((cast["monsters"][0]["health"], cast["energy"]), (4, 5))

        with self.serve():
            restored = self.enter(avatar)
            self.assertEqual(restored["learned_skills"], ["pulse"])
            self.assertEqual(restored["skill_bar"][:2], ["pulse", "strike"])
            self.assertEqual(restored["coins"], 3)
            self.assertEqual(self.command("skill_learn", "pulse", key="learn-pulse"), learned)
            self.assertEqual(self.enter(avatar), restored)

    def test_upgrading_learned_skill_changes_the_existing_binding_after_restart(self):
        """Spend the upgrade cost once and apply the new rank to a bound skill.

        Cast at the first rank, upgrade on the same role, and resume the
        fight after restarting. The existing cooldown still applies.
        """
        bind = {"slot": 1, "skill": "pulse"}
        cast = {"slot": 1, "monster": "field-mote"}
        with self.serve():
            avatar = self.create("Training Apprentice")
            self.enter(avatar)
            self.assertEqual(self.command("skill_upgrade", "pulse", status=409), {"error": "skill_not_learned"})
            self.walk(1, 2, 3)
            self.command("talk", "lab-guide")
            learned = self.command("skill_learn", "pulse")
            self.assertEqual(learned["coins"], 3)
            self.command("skill_assign", bind)
            self.command("travel", "field-path")
            self.walk(1, 2)
            first = self.command("skill_use", cast)
            self.assertEqual((first["monsters"][0]["health"], first["energy"]), (4, 5))
            advanced = self.command("skill_upgrade", "pulse", key="rank-up")
            self.assertEqual(
                (advanced["skill_ranks"], advanced["coins"], advanced["skill_bar"][0]), ({"pulse": 2}, 0, "pulse")
            )
            self.assertEqual(self.command("skill_use", cast, status=409), {"error": "skill_on_cooldown"})

        with self.serve():
            self.assertEqual(self.enter(avatar), advanced)
            self.assertEqual(self.command("skill_upgrade", "pulse", key="rank-up"), advanced)
            self.assertEqual(self.command("skill_upgrade", "pulse", status=409), {"error": "skill_upgrade_unavailable"})
            self.now += 2
            applied = self.command("skill_use", cast)
            self.assertEqual(applied["monsters"], [])
            self.assertEqual((applied["xp"], applied["energy"], applied["coins"]), (advanced["xp"] + 3, 4, 0))

    def test_skill_reset_clears_only_the_learned_skill_and_replays_after_restart(self):
        """Forget a purchased skill without a refund or changes to unrelated slots."""
        with self.serve():
            avatar = self.create("Meadow Apprentice")
            self.enter(avatar)
            self.assertEqual(self.command("skill_reset", "pulse", status=409), {"error": "skill_reset_locked"})
            self.command("talk", "lab-guide")
            self.assertEqual(self.command("skill_reset", "strike", status=409), {"error": "skill_not_resettable"})
            self.command("skill_learn", "pulse")
            self.command("skill_learn", "focus-bolt")
            for slot, skill in enumerate(("focus-bolt", "pulse", "strike", "spark"), start=1):
                self.command("skill_assign", {"slot": slot, "skill": skill})
            self.walk(1, 2, 3, 4)
            self.command("travel", "field-path")
            self.walk(1)
            self.command("gather", "reed-bank")
            self.command("sell", "reed")
            self.command("sell", "tonic")
            self.command("skill_upgrade", "pulse")
            self.walk(2)
            charged = self.command("skill_use", {"slot": 1, "monster": "field-mote"}, key="prepare")
            self.assertEqual(charged["skill_ranks"], {"pulse": 2})
            with patch.dict(CONTENT, skill_reset={"requires": "field-study"}):
                self.assertEqual(self.command("skill_reset", "pulse", status=409), {"error": "skill_reset_locked"})
            self.assertEqual(self.enter(avatar), charged)
            first = self.command("skill_reset", "pulse")
            self.assertEqual(first["learned_skills"], ["focus-bolt"])
            self.assertNotIn("pulse", first.get("skill_ranks", {}))
            self.assertEqual(first["skill_bar"], ["focus-bolt", None, "strike", "spark"])
            self.assertEqual(first["pending_cast"], charged["pending_cast"])
            self.assertEqual(first["coins"], charged["coins"])
            self.assertEqual(self.command("skill_reset", "pulse", status=409), {"error": "skill_not_learned"})

            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_reset_receipt BEFORE INSERT ON campaign_requests
                    WHEN NEW.request_id = 'reset-focus' BEGIN SELECT RAISE(IGNORE); END
                """)
                try:
                    self.assertEqual(
                        self.command("skill_reset", "focus-bolt", key="reset-focus", status=503),
                        {"error": "storage_unavailable"},
                    )
                    self.assertEqual(self.enter(avatar), first)
                finally:
                    database.execute("DROP TRIGGER skip_reset_receipt")

            reset = self.command("skill_reset", "focus-bolt", key="reset-focus")
            self.assertFalse(reset.get("learned_skills"))
            self.assertEqual(reset["skill_bar"], [None, None, "strike", "spark"])
            self.assertNotIn("pending_cast", reset)
            for field in ("coins", "energy", "monsters"):
                self.assertEqual(reset[field], charged[field])

        with self.serve():
            self.now += 2
            self.assertEqual(self.enter(avatar), reset)
            self.assertEqual(self.command("skill_use", {"slot": 1, "monster": "field-mote"}, key="prepare"), charged)
            self.assertEqual(self.enter(avatar), reset)
            self.assertEqual(
                self.command("use_skill", "field-mote", skill="focus-bolt", status=409), {"error": "skill_not_learned"}
            )
            cast = self.command("skill_use", {"slot": 4, "monster": "field-mote"})
            self.assertEqual((cast["monsters"][0]["health"], cast["energy"]), (2, 4))
            self.assertEqual(self.command("skill_reset", "focus-bolt", key="reset-focus"), reset)
            self.assertEqual(self.enter(avatar), cast)

    def test_skill_reset_is_disabled_without_an_authored_policy(self):
        """Leave acquired skills and bindings unchanged when reset is unavailable."""
        with patch.dict(CONTENT, skill_reset=None), self.serve():
            avatar = self.create("Another Apprentice")
            self.enter(avatar)
            self.command("talk", "lab-guide")
            self.command("skill_learn", "pulse")
            bound = self.command("skill_assign", {"slot": 2, "skill": "pulse"})
            self.assertEqual(self.command("skill_reset", "pulse", status=404), {"error": "skill_reset_disabled"})
            self.assertEqual(self.enter(avatar), bound)

    def test_charged_skill_can_be_stopped_without_expenditure_and_then_released(self):
        """Cancel a staged hit, including on movement, and charge its energy only on release."""
        cast = {"slot": 1, "monster": "field-mote"}
        with self.serve():
            avatar = self.create("Focus Apprentice")
            self.enter(avatar)
            self.walk(1, 2, 3)
            self.command("talk", "lab-guide")
            self.command("skill_learn", "focus-bolt")
            self.command("skill_assign", {"slot": 1, "skill": "focus-bolt"})
            self.command("travel", "field-path")
            self.walk(1, 2)
            charged = self.command("skill_use", cast, key="initial-focus")
            self.assertEqual(
                charged["pending_cast"],
                {
                    "skill": "focus-bolt",
                    "target": "field-mote",
                    "ready_at": self.now + 2,
                },
            )
            self.assertEqual((charged["monsters"][0]["health"], charged["energy"]), (6, 6))
            self.assertEqual(self.command("skill_use", cast, key="initial-focus"), charged)
            self.command("skill_use", cast, status=409)
            stopped = self.command("skill_interrupt", key="stop-focus")
            self.assertNotIn("pending_cast", stopped)
            self.assertEqual((stopped["monsters"], stopped["energy"]), (charged["monsters"], 6))
            self.command("skill_interrupt", status=409)
            self.command("skill_use", cast)
            self.assertNotIn("pending_cast", self.command("move", [3, 0, 0]))
            charged_near_enemy = self.command("skill_use", cast)
            hit = self.command("wait")
            self.assertNotIn("pending_cast", hit)
            self.assertLess(hit["health"], charged_near_enemy["health"])
            self.command("move", [2, 0, 0])
            pending = self.command("skill_use", cast)

        with self.serve():
            self.assertEqual(self.enter(avatar)["pending_cast"], pending["pending_cast"])
            self.now += 60
            released = self.command("skill_use", cast, key="release-focus")
            self.assertNotIn("pending_cast", released)
            self.assertEqual((released["monsters"][0]["health"], released["energy"]), (3, 4))
            self.assertEqual(self.command("skill_use", cast, key="release-focus"), released)
            self.command("skill_use", cast, status=409)
            state = self.enter(avatar)
            self.assertEqual((state["monsters"], state["energy"]), (released["monsters"], 4))

    def test_invalid_charge_release_windows_are_rejected_at_startup(self):
        """Reject nonpositive and noninteger windows in base skills and upgrades."""
        for value in (0, -1, True, "3"):
            for entry in ({"release_window_seconds": value}, {"upgrades": [{"release_window_seconds": value}]}):
                with self.subTest(entry=entry), patch.dict(CONTENT["skills"]["focus-bolt"], entry):
                    with self.assertRaisesRegex(ValueError, "focus-bolt.*release_window_seconds"):
                        with LocalWorldServer(self.database, TEST_KEY, port=0):
                            pass

    def test_ready_charge_expires_at_the_configured_deadline_after_restart(self):
        """Release before the deadline or start charging anew at the deadline."""
        cast = {"slot": 1, "monster": "field-mote"}
        for now, can_release in ((2_005, False), (2_004, True)):
            with self.subTest(now=now), patch.dict(CONTENT["skills"]["focus-bolt"], release_window_seconds=3):
                self.now = 2_000
                with self.serve():
                    avatar = self.create(f"Window Apprentice {now}")
                    self.enter(avatar)
                    self.walk(1, 2, 3)
                    self.command("talk", "lab-guide")
                    self.command("skill_learn", "focus-bolt")
                    self.command("skill_assign", {"slot": 1, "skill": "focus-bolt"})
                    self.command("travel", "field-path")
                    self.walk(1, 2)
                    charged = self.command("skill_use", cast, key=f"prepare-{now}")

                with self.serve():
                    self.now = now
                    restored = self.enter(avatar)
                    status, state = request(self.port, "GET", "/world/state", self.token)
                    self.assertEqual(status, 200, state)
                    self.assertEqual(state["campaign"], restored)
                    if can_release:
                        self.assertEqual(restored["pending_cast"].get("expires_at"), 2_005)
                        released = self.command("skill_use", cast)
                        self.assertNotIn("pending_cast", released)
                        self.assertEqual((released["monsters"][0]["health"], released["energy"]), (3, 4))
                    else:
                        self.assertNotIn("pending_cast", restored)
                        self.assertEqual(
                            self.command("skill_interrupt", status=409), {"error": "no_pending_skill_charge"}
                        )
                        self.assertEqual(self.command("skill_use", cast, key=f"prepare-{now}"), charged)
                        prepared = self.command("use_skill", "field-mote", skill="focus-bolt")
                        self.assertEqual(
                            prepared["pending_cast"],
                            {
                                "skill": "focus-bolt",
                                "target": "field-mote",
                                "ready_at": 2_007,
                                "expires_at": 2_010,
                            },
                        )
                        self.assertEqual((prepared["monsters"], prepared["energy"]), (charged["monsters"], 6))

    def test_same_scene_portal_cancels_the_prepared_skill_after_restart(self):
        """Cancel a hit when the role moves through the field's same-scene portal."""
        cast = {"slot": 1, "monster": "field-mote"}
        with self.serve():
            avatar = self.create("Portal Apprentice")
            self.enter(avatar)
            self.walk(1, 2, 3)
            self.command("talk", "lab-guide")
            self.command("skill_learn", "focus-bolt")
            self.command("skill_assign", {"slot": 1, "skill": "focus-bolt"})
            self.command("travel", "field-path")
            self.walk(1, 2)
            charged = self.command("skill_use", cast, key="before-portal")
            stationary = self.command("move", [2, 0, 0])
            self.assertEqual(stationary["pending_cast"], charged["pending_cast"])

            shifted = self.command("travel", "field-shift", key="field-portal")
            self.assertEqual((shifted["scene"], shifted["position"]), ("lab-field", [4, 0, 2]))
            self.assertNotIn("pending_cast", shifted)
            self.assertEqual((shifted["monsters"], shifted["energy"]), (charged["monsters"], charged["energy"]))

        with self.serve():
            self.assertNotIn("pending_cast", self.enter(avatar))
            self.now += 2
            self.assertEqual(self.command("skill_use", cast, key="before-portal"), charged)
            self.assertEqual(self.command("travel", "field-shift", key="field-portal"), shifted)
            self.assertNotIn("pending_cast", self.enter(avatar))
            prepared = self.command("skill_use", cast)
            self.assertEqual(prepared["pending_cast"]["ready_at"], self.now + 2)
            self.assertEqual((prepared["monsters"], prepared["energy"]), (shifted["monsters"], shifted["energy"]))
            self.now += 2
            released = self.command("skill_use", cast)
            self.assertEqual((released["monsters"][0]["health"], released["energy"]), (3, 4))

    def test_skill_bar_moves_only_to_empty_slots_and_persists_removal(self):
        """Store role-specific bindings and cast through a moved slot after restart."""
        with self.serve():
            avatar = self.create("Panel Owner")
            spare = self.create("Other Panel")
            self.assertEqual(self.enter(avatar).get("skill_bar"), [None, None, None, None])
            self.assertEqual(
                self.command("skill_assign", {"slot": 1, "skill": "strike"})["skill_bar"], ["strike", None, None, None]
            )
            before = self.command("skill_assign", {"slot": 2, "skill": "spark"})
            for slot in (False, 0, 5):
                with self.subTest(slot=slot):
                    result = self.command("skill_assign", {"slot": slot, "skill": "strike"}, status=400)
                    self.assertEqual(result, {"error": "invalid_skill_slot"})
            self.assertEqual(
                self.command("skill_assign", {"slot": 4, "skill": "unknown"}, status=404), {"error": "skill_not_found"}
            )
            for target, error in (
                ({"slot": 2, "destination": 1}, "skill_slot_occupied"),
                ({"slot": 3, "destination": 4}, "skill_slot_empty"),
            ):
                with self.subTest(target=target):
                    self.assertEqual(self.command("skill_move", target, status=409), {"error": error})
            self.assertEqual(
                self.command("skill_assign", {"slot": 4, "skill": "spark"}, status=409),
                {"error": "skill_already_bound"},
            )
            self.assertEqual(request(self.port, "GET", "/world/state", self.token), (200, {"campaign": before}))
            moved = self.command("skill_move", {"slot": 2, "destination": 3}, key="move-spark")
            self.assertEqual(moved["skill_bar"], ["strike", None, "spark", None])
            self.assertEqual(self.command("skill_move", {"destination": 3, "slot": 2}, key="move-spark"), moved)

        with self.serve():
            self.assertEqual(self.enter(avatar)["skill_bar"], ["strike", None, "spark", None])
            self.walk(1, 2, 3, 4)
            self.command("travel", "field-path")
            self.walk(1, 2)
            cast = self.command("skill_use", {"slot": 3, "monster": "field-mote"}, key="cast-from-panel")
            self.assertEqual(cast["energy"], 4)
            self.assertEqual(cast["monsters"][0]["health"], 2)
            self.assertEqual(
                self.command("skill_use", {"slot": 3, "monster": "field-mote"}, status=409),
                {"error": "skill_on_cooldown"},
            )
            removed = self.command("skill_remove", {"slot": 3})
            self.assertEqual(removed["skill_bar"], ["strike", None, None, None])
            self.assertEqual(
                self.command("skill_use", {"slot": 3, "monster": "field-mote"}, status=409),
                {"error": "skill_slot_empty"},
            )
            retry = self.command("skill_use", {"monster": "field-mote", "slot": 3}, key="cast-from-panel")
            self.assertEqual(retry, cast)
            self.assertEqual(request(self.port, "GET", "/world/state", self.token), (200, {"campaign": removed}))

        with self.serve():
            self.assertEqual(self.enter(avatar)["skill_bar"], ["strike", None, None, None])
            self.assertEqual(self.enter(spare)["skill_bar"], [None, None, None, None])

    def test_tutorial_achievement_counts_completed_quests_and_grants_one_reward(self):
        """Restore achievement progress and a single reward for the selected role."""
        identifier = "guide-and-field"
        initial = {"id": identifier, "completed": 0, "required": 2, "claimed": False}
        complete = {**initial, "completed": 2}
        with self.serve():
            avatar = self.create("Field Guide")
            observer = self.create("Observer")
            third = self.create("Third Role")
            self.assertEqual(self.enter(avatar).get("achievement"), initial)
            self.assertEqual(self.command("claim_achievement", identifier, status=409), {"error": "achievement_locked"})
            first = self.command("talk", "lab-guide")
            self.assertEqual(first["achievement"], {**initial, "completed": 1})
            field = self.finish_field()
            self.assertEqual(field["achievement"], complete)

        with self.serve():
            before = self.enter(avatar)
            self.assertEqual(before["achievement"], complete)
            awarded = self.command("claim_achievement", identifier, key="achievement-award")
            self.assertEqual(awarded["achievement"], {**complete, "claimed": True})
            self.assertEqual(awarded["items"]["tonic"], before["items"]["tonic"] + 1)
            self.assertEqual(self.command("claim_achievement", identifier, key="achievement-award"), awarded)
            self.assertEqual(
                self.command("claim_achievement", identifier, status=409), {"error": "achievement_already_claimed"}
            )

        with self.serve():
            self.assertEqual(self.enter(avatar), awarded)
            self.assertEqual(self.command("claim_achievement", identifier, key="achievement-award"), awarded)
            self.assertEqual(self.enter(observer)["achievement"], initial)
            other_state = self.enter(third)
            self.assertEqual(other_state["achievement"], initial)
            self.assertEqual(other_state["items"]["tonic"], 1)
            self.assertEqual(self.command("claim_achievement", identifier, status=409), {"error": "achievement_locked"})
