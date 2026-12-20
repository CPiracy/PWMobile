"""Exercise complete seven-node native Practice stages over the local TCP listener."""

import unittest
from contextlib import closing
from functools import partial
from unittest.mock import patch

import test_global_game as fixture
import test_global_practice as practice_fixture
from protocol.fixture_fields import blob, integer, scalar_fields

from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import load_bag


class SevenNodePracticeTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take = fixture.GlobalGameTest.take
    take_body = fixture.GlobalGameTest.take_body
    replies = practice_fixture.GlobalPracticeTest.replies

    def test_native_seven_node_stages_restore_and_award_once(self):
        """Buy each final rank, complete two stages and restore their independent results."""
        nodes = {17: tuple(range(70171, 70178)), 19: tuple(range(70191, 70198))}
        max_ranks = {17: 11, 19: 2}
        bonuses = {17: 5, 19: 7}
        profile = []
        for stage, candidates in nodes.items():
            for index, node in enumerate(candidates):
                entry = {
                    "node_id": node,
                    "profession": 4,
                    "min_level": 179,
                    "ranks": [{"silver_cost": 3}] * max_ranks[stage],
                }
                if index == 0:
                    entry["breakthrough"] = {
                        "stage": stage,
                        "native": True,
                        "required_mission": 4212,
                        "pill_id": 2075,
                        "chance_per_pill": 100,
                        "luck_bonus": bonuses[stage],
                        "candidate_node_ids": list(candidates),
                        **({"previous_stage": 17} if stage == 19 else {}),
                    }
                profile.append(entry)
        quest = {
            "mission_id": 4212,
            "scene_class": 11,
            "npc": {"data_id": 123, "position": list(fixture.SPAWN), "radius": 2},
            "action": {"complete_on_accept": True},
            "unlock_function": 130,
            "unlock_function_min_level": 179,
        }
        bag = {"slots": 2, "items": {"2075": {"max_stack": 10, "bound": True}}}
        factory = partial(GlobalGameServer, practice=profile)
        serve = partial(
            self.serve,
            game_factory=factory,
            bag=bag,
            quest=quest,
            starting_stats={"4:0": fixture.LAB_STARTING_STATS["1:0"]},
        )

        def state(stage, level, chance=0):
            """Encode a native stage snapshot with its open flag and chance."""
            return blob(1, integer(1, stage) + integer(2, int(level > 0)) + integer(3, level) + integer(4, chance))

        for phase in (0, 1, 2):
            with serve() as (web, game), closing(web.connect()) as db:
                if phase == 0:
                    role = game.create_role("local", "SevenPractice", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])[
                        "id"
                    ]
                    self.assertTrue(game.grant_item("local", role, 2075, 3))
                    with db:
                        db.execute("UPDATE global_role_stats SET level=179, luck=7 WHERE character_id=?", (role,))
                        db.execute("INSERT INTO global_wallet VALUES (?, 0, 500)", (role,))
                        db.execute(
                            "INSERT INTO global_missions (character_id, mission_id, stage) VALUES (?, 4212, 3)", (role,)
                        )
                        for stage, candidates in nodes.items():
                            db.executemany(
                                "INSERT INTO global_practice_ranks VALUES (?, ?, ?)",
                                [(role, node, max_ranks[stage] - (node == candidates[-1])) for node in candidates],
                            )
                with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    snapshot = dict(self.replies(client))
                    self.assertEqual(snapshot[10698], state(17, 2 if phase else 0) + state(19, 2 if phase == 2 else 0))
                    client.send(10276, integer(1, 1))
                    self.assertEqual(dict(scalar_fields(dict(self.replies(client))[10433])), {1: 130, 2: 1})

                    def send(message, value, count=None):
                        """Send the request and collect its observable outcome."""
                        client.send(message, integer(1, value) + (integer(2, count) if count is not None else b""))
                        return dict(self.replies(client))

                    if phase < 2:
                        stage = (17, 19)[phase]
                        last = nodes[stage][-1]
                        self.assertEqual(send(12018, stage), {})
                        self.assertEqual(send(10508, stage, 0), {})
                        self.assertEqual(send(10393, stage), {})
                        if phase == 0:
                            self.assertEqual(send(12018, 19), {})
                        self.assertEqual(send(11710, last)[10377], integer(1, last) + integer(2, max_ranks[stage]))
                        self.assertEqual(send(11710, last), {})
                        self.assertEqual(send(12018, stage)[10481], state(stage, 1))
                        self.assertEqual(send(10508, stage, 0)[10481], state(stage, 1, 100))
                        self.assertEqual(send(10508, stage, 0), {})
                        with patch("pwm.game.global_practice.choice", side_effect=lambda candidates: candidates[-1]):
                            result = send(10393, stage)
                        self.assertEqual(result[10481], state(stage, 2))
                        self.assertEqual(dict(scalar_fields(result[12955])), {1: stage, 2: 2, 3: 0, 4: last})
                    for stage in (17, 19)[: phase + 1]:
                        self.assertEqual(send(12018, stage), {})
                        self.assertEqual(send(10508, stage, 0), {})
                        self.assertEqual(send(10393, stage), {})
                    completed = min(phase + 1, 2)
                    self.assertEqual(load_bag(db, role)[0].quantity, 3 - completed)
                    self.assertEqual(
                        db.execute("SELECT balance FROM global_wallet WHERE character_id=?", (role,)).fetchone()[0],
                        500 - 3 * completed,
                    )
                    receipts = db.execute(
                        "SELECT stage, node_id FROM global_practice_breakthroughs WHERE character_id=? ORDER BY stage",
                        (role,),
                    )
                    self.assertEqual(
                        [tuple(row) for row in receipts], [(stage, nodes[stage][-1]) for stage in (17, 19)[:completed]]
                    )
                    expected_ranks = {
                        node: max_ranks[stage] - (int(stage == 19 and phase == 0 and node == candidates[-1]))
                        for stage, candidates in nodes.items()
                        for node in candidates
                    }
                    stored = dict(
                        db.execute("SELECT node_id, rank FROM global_practice_ranks WHERE character_id=?", (role,))
                    )
                    self.assertEqual(stored, expected_ranks)
                    client.send(12356)
                    stats = dict(scalar_fields(dict(scalar_fields(dict(self.replies(client))[10333]))[1]))
                    self.assertEqual(stats[104], 7 + sum(bonuses[stage] for stage in (17, 19)[:completed]))

    def test_completed_stage_stays_completed_when_candidates_change(self):
        """Keep a stage receipt authoritative when the chosen node leaves its candidate list."""
        candidates = tuple(range(70171, 70179))
        quest = {
            "mission_id": 4212,
            "scene_class": 11,
            "npc": {"data_id": 123, "position": list(fixture.SPAWN), "radius": 2},
            "action": {"complete_on_accept": True},
        }
        bag = {"slots": 2, "items": {"2075": {"max_stack": 10, "bound": True}}}
        for phase in (0, 1):
            profile = [{"node_id": node, "profession": 4, "min_level": 179, "silver_cost": 3} for node in candidates]
            selected = (*candidates[:6], candidates[6 + phase])
            profile[0]["breakthrough"] = {
                "stage": 17,
                "native": True,
                "required_mission": 4212,
                "pill_id": 2075,
                "chance_per_pill": 100,
                "candidate_node_ids": list(selected),
            }
            factory = partial(GlobalGameServer, practice=profile)
            with (
                self.serve(
                    game_factory=factory,
                    quest=quest,
                    bag=bag,
                    starting_stats={"4:0": fixture.LAB_STARTING_STATS["1:0"]},
                ) as (web, game),
                closing(web.connect()) as db,
            ):
                if phase == 0:
                    role = game.create_role("local", "CandidateReceipt", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])[
                        "id"
                    ]
                    self.assertTrue(game.grant_item("local", role, 2075, 3))
                    with db:
                        db.execute("UPDATE global_role_stats SET level=179 WHERE character_id=?", (role,))
                        db.execute(
                            "INSERT INTO global_missions (character_id, mission_id, stage) VALUES (?, 4212, 3)", (role,)
                        )
                        db.executemany(
                            "INSERT INTO global_practice_ranks VALUES (?, ?, 1)", [(role, node) for node in candidates]
                        )
                with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    snapshot = dict(self.replies(client))[10698]
                    self.assertEqual(
                        snapshot, blob(1, integer(1, 17) + integer(2, phase) + integer(3, phase * 2) + integer(4, 0))
                    )
                    client.send(10276, integer(1, 1))
                    self.replies(client)
                    for message in (12018, 10508, 10393):
                        with patch("pwm.game.global_practice.choice", side_effect=lambda values: values[-1]):
                            client.send(message, integer(1, 17))
                            packets = self.replies(client)
                        if phase == 1:
                            self.assertEqual(packets, [])
                    receipts = db.execute(
                        "SELECT node_id FROM global_practice_breakthroughs WHERE character_id=? AND stage=17", (role,)
                    )
                    self.assertEqual([row[0] for row in receipts], [candidates[6]])
                    self.assertEqual(load_bag(db, role)[0].quantity, 2)
