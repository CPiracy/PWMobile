"""Exercise a timed private rescue and a distinct public mission delivery."""

import struct
import unittest
from dataclasses import replace

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
from loopback_client import pending_packets, position
from protocol.fixture_fields import integer, scalar_fields

from pwm.db import missions as mission_store
from pwm.game.global_game import LEAVE_COPY_SCENE, Scene, SceneNpc
from pwm.game.global_missions import (
    ACCEPTED,
    COMPLETED,
    MISSION_STATE,
    TURNED_IN,
    WAIT_ENTER_COPY_SCENE,
    parse_missions,
)
from pwm.game.global_shop import SILVER_COIN, wallet_balance
from pwm.game.navigation import PoleGrid

CITY, PRIVATE = 11, 185
PRIOR, ARRIVAL, SURVEY, CARRY, REPORT = 7620, 7621, 7622, 7623, 7624
SPAWN = (0.25, 2.5, 0.25)
ENTRY, SURVEY_POINT = (0.75, 2.5, 0.25), (1.25, 2.5, 0.25)
CARRY_POINT, ENDPOINT, RECIPIENT = (2.25, 2.5, 0.25), (3.25, 2.5, 0.25), (4.25, 2.5, 0.25)


def escort_profiles():
    """Define an ordered private journey with one timed rescue and remote report."""
    giver = {"data_id": 602, "position": list(SPAWN), "radius": 0.2}
    return [
        {"scene_class": CITY, "mission_id": PRIOR, "npc": giver, "action": {"complete_on_accept": True}},
        {
            "scene_class": CITY,
            "mission_id": ARRIVAL,
            "npc": giver,
            "action": {"arrival_scene": PRIVATE},
            "auto_accept_next": SURVEY,
        },
        {
            "scene_class": PRIVATE,
            "mission_id": SURVEY,
            "npc": None,
            "action": {"position": list(SURVEY_POINT), "radius": 0.2},
            "turn_in_on_move": True,
        },
        {
            "scene_class": PRIVATE,
            "mission_id": REPORT,
            "npc": None,
            "turn_in_npc": {"scene_class": CITY, "data_id": 603, "position": list(RECIPIENT), "radius": 0.2},
            "action": {"position": list(ENDPOINT), "radius": 0.2},
            "arrival_report": True,
            "accept_in_arrival": True,
            "area_prerequisite": {
                "area_mission_id": CARRY,
                "scene_class": PRIVATE,
                "areas": [{"position": list(CARRY_POINT), "radius": 0.2, "seconds": 2}],
            },
            "silver": 11,
        },
    ]


def escort_scenes():
    """Return checked private and public scenes with a real reporting contact."""
    floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 5.0, 0.5, 0.0, 10, 1) + floor * 10)
    return (
        Scene(
            CITY,
            SPAWN,
            ground=ground,
            require_ground_contact=True,
            npcs=(SceneNpc(6002, 602, SPAWN, 1, 0), SceneNpc(6003, 603, RECIPIENT, 1, 0)),
        ),
        Scene(PRIVATE, ENTRY, ground=ground, require_ground_contact=True, exit_to=CITY, arrival_only=True),
    )


def test_escort_profile_derives_remote_arrival_report():
    """Retain an explicit private acceptance and ordinary public delivery."""
    report = parse_missions(escort_profiles())[REPORT]
    assert report.remote_arrival_report
    assert report.arrival_continuation
    assert report.accept_in_arrival
    assert report.scene_class == PRIVATE and report.turn_in_npc.scene_class == CITY
    assert report.area_prerequisite.areas[0].seconds == 2
    assert report.entry(COMPLETED, scene_class=CITY).targets[0].state == COMPLETED
    assert report.entry(ACCEPTED, scene_class=CITY).targets[0].state == WAIT_ENTER_COPY_SCENE


@pytest.mark.parametrize(
    "problem",
    [
        "untimed",
        "two_targets",
        "public_step",
        "same_map",
        "no_accept_in_arrival",
        "automatic",
        "no_area",
        "overlap",
        "wrong_parent",
    ],
)
def test_escort_requires_one_timed_private_step_and_manual_continuation(problem):
    """Reject a remote report with ambiguous movement or bypassable carry admission.

    Args:
        problem: Extra, incompatible or missing profile condition.
    """
    plan = escort_profiles()
    quest = plan[-1]
    area = quest["area_prerequisite"]
    if problem == "untimed":
        area["areas"][0]["seconds"] = 0
    elif problem == "two_targets":
        area["areas"].append({"position": list(ENTRY), "radius": 0.2, "seconds": 2})
    elif problem == "public_step":
        area["scene_class"] = CITY
    elif problem == "same_map":
        quest["turn_in_npc"]["scene_class"] = PRIVATE
    elif problem == "no_accept_in_arrival":
        quest["accept_in_arrival"] = False
    elif problem == "automatic":
        plan[-2]["auto_accept_next"] = REPORT
    elif problem == "overlap":
        quest["action"]["position"] = list(CARRY_POINT)
    elif problem == "wrong_parent":
        quest["prerequisite_id"] = ARRIVAL
    else:
        del quest["area_prerequisite"]
    with pytest.raises(ValueError):
        parse_missions(plan)


class EscortMissionTest(unittest.TestCase):
    """Run the complete rescue through owned native TCP sessions and world restarts."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    assert_mission_entry = fixture.GlobalGameTest.assert_mission_entry
    reply = walk_fixture.ArrivalWalkTest.reply
    barrier = walk_fixture.ArrivalWalkTest.barrier
    assignment = walk_fixture.ArrivalWalkTest.assignment

    def move(self, client, point):
        """Send checked native movement and wait for its persistence."""
        client.send(13032, position(point))
        self.barrier(client)

    def carry(self, client, state=COMPLETED):
        """Submit an explicit state change for the local timed rescue target."""
        client.send(12040, integer(1, CARRY) + integer(2, 0) + integer(3, state))
        self.barrier(client)

    def state(self, game, role):
        """Read both server stages, the local receipt and the actual wallet."""
        with game.world.transaction() as database:
            return (
                mission_store.mission_stage(database, role, SURVEY),
                mission_store.mission_stage(database, role, CARRY),
                mission_store.mission_stage(database, role, REPORT),
                set(mission_store.area_receipts(database, role, CARRY)),
                wallet_balance(database, role, SILVER_COIN, 0),
            )

    def accept(self, client, mission, *, allowed):
        """Check the native acceptance response for the requested stage."""
        client.send(11257, integer(1, mission))
        reply = self.reply(client, 10482)
        self.assertEqual(reply[2], int(allowed))
        if allowed:
            self.assert_mission_entry(reply[1], mission, WAIT_ENTER_COPY_SCENE if mission == ARRIVAL else ACCEPTED)
        self.barrier(client)

    def commit(self, client, mission, *, allowed):
        """Check the native hand-in result without fabricating a reward."""
        client.send(12895, integer(1, mission))
        self.assertEqual(self.reply(client, 12550), {1: mission, 2: int(allowed)})

    def reach_survey(self, client, role, game, now):
        """Complete the entry and test that rescue remains locked before the survey.

        Args:
            client: Acknowledged owner connection.
            role: Stored character ID.
            game: Current listener with mission evidence.
            now: Controlled game clock shared with the listener.
        """
        self.accept(client, PRIOR, allowed=True)
        self.commit(client, PRIOR, allowed=True)
        self.accept(client, ARRIVAL, allowed=True)
        client.send(11385, integer(1, ARRIVAL))
        self.assignment(client, role, PRIVATE)
        self.move(client, CARRY_POINT)
        self.carry(client, ACCEPTED)
        now[0] += 2
        self.carry(client)
        self.assertEqual(self.state(game, role), (ACCEPTED, None, None, set(), 0))
        client.send(LEAVE_COPY_SCENE)
        self.scene_transition(client, role, CITY)
        client.send(11385, integer(1, REPORT))
        self.barrier(client)
        self.assertEqual(self.state(game, role), (ACCEPTED, None, None, set(), 0))
        client.send(11385, integer(1, SURVEY))
        self.scene_transition(client, role, PRIVATE)
        self.move(client, SURVEY_POINT)

    def scene_transition(self, client, role, expected, *, report_stage=None):
        """Confirm assignment without publishing a false or regressed report stage.

        Args:
            client: Acknowledged loopback connection changing maps.
            role: Owner of the expected scene instance.
            expected: Exact registered scene class.
            report_stage: Expected report notification before assignment, if any.
        """
        states, assignment = [], None
        for opcode, payload in pending_packets(client, 10954):
            fields = dict(scalar_fields(payload))
            if opcode == MISSION_STATE and fields.get(1) == REPORT:
                states.append(fields[3])
            if opcode == 10954:
                assignment = fields
                break
        self.assertIsNotNone(assignment)
        self.assertEqual(
            (assignment[1], assignment[2], assignment[5]), (expected, role if expected == PRIVATE else 1, role)
        )
        if report_stage is None:
            self.assertEqual(states, [])
        else:
            self.assertTrue(states and all(state == report_stage for state in states), states)
        self.reply(client, 12507)
        client.send(10276, integer(1, 1))
        self.barrier(client)

    def test_escort_early_leave_restart_and_public_delivery(self):
        """Keep a paid receipt through leave and restart, paying only after the remote report."""
        source, private = escort_scenes()
        options = dict(quest=escort_profiles(), extra_scenes=(private,), starting_stats=fixture.LAB_STARTING_STATS)
        now = [1000.0]
        empty = (TURNED_IN, None, None, set(), 0)
        carried = (TURNED_IN, None, None, {0}, 0)
        with self.serve(source, **options) as (web, game):
            web.clock = lambda: now[0]
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "RescueOwner")
                self.assignment(client, role, CITY)
                client.send(11385, integer(1, REPORT))
                self.barrier(client)
                self.assertEqual(game.role("local", role)["scene_class"], CITY)
                self.reach_survey(client, role, game, now)
                self.assertEqual(self.state(game, role), empty)
                self.accept(client, REPORT, allowed=False)
                self.move(client, ENDPOINT)
                self.assertEqual(self.state(game, role), empty)
                self.move(client, CARRY_POINT)
                self.carry(client, ACCEPTED)
                now[0] += 1
                self.carry(client)
                self.assertEqual(self.state(game, role), empty)
                client.send(LEAVE_COPY_SCENE)
                self.scene_transition(client, role, CITY)
                now[0] += 2
                self.carry(client)
                self.assertEqual(self.state(game, role), empty)
                self.assertFalse(game.transfer_role("local", role, PRIVATE))
                client.send(11385, integer(1, REPORT))
                self.scene_transition(client, role, PRIVATE)
                self.move(client, CARRY_POINT)
                self.carry(client)
                self.assertEqual(self.state(game, role), empty)
                self.carry(client, ACCEPTED)
                now[0] += 2
                self.carry(client)
                self.carry(client)
                self.assertEqual(self.state(game, role), carried)
                client.send(LEAVE_COPY_SCENE)
                self.scene_transition(client, role, CITY)
                self.accept(client, REPORT, allowed=False)
                self.move(client, RECIPIENT)
                self.commit(client, REPORT, allowed=False)
                self.assertEqual(self.state(game, role), carried)
            with self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as client:
                self.take(client, 10003)
                other = self.create(client, "RescueWitness")
                self.assignment(client, other, CITY)
                self.reach_survey(client, other, game, now)
                self.move(client, CARRY_POINT)
                self.carry(client)
                self.accept(client, REPORT, allowed=False)
                self.assertIsNone(
                    game.save_position(
                        "second",
                        other,
                        ENDPOINT,
                        scene=replace(private, instance=role),
                        mission_progress=True,
                        move_from=CARRY_POINT,
                        ground_profile=private.ground_profile,
                    )
                )
                self.assertEqual(self.state(game, other), empty)
                self.assertEqual(self.state(game, role), carried)
        with self.serve(source, **options) as (web, game):
            web.clock = lambda: now[0]
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.reply(client, 12354)
                self.assignment(client, role, CITY)
                self.assertEqual(self.state(game, role), carried)
                client.send(11385, integer(1, REPORT))
                self.scene_transition(client, role, PRIVATE)
                self.accept(client, REPORT, allowed=True)
                self.assertEqual(self.state(game, role), (TURNED_IN, None, ACCEPTED, {0}, 0))
                client.send(LEAVE_COPY_SCENE)
                self.scene_transition(client, role, CITY, report_stage=WAIT_ENTER_COPY_SCENE)
                self.move(client, RECIPIENT)
                self.commit(client, REPORT, allowed=False)
                self.assertEqual(self.state(game, role), (TURNED_IN, None, ACCEPTED, {0}, 0))
        with self.serve(source, **options) as (web, game):
            web.clock = lambda: now[0]
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.reply(client, 12354)
                self.assignment(client, role, CITY)
                self.assertEqual(self.state(game, role), (TURNED_IN, None, ACCEPTED, {0}, 0))
                client.send(11385, integer(1, REPORT))
                self.scene_transition(client, role, PRIVATE, report_stage=ACCEPTED)
                self.assertIsNone(
                    game.save_position(
                        "local",
                        role,
                        ENDPOINT,
                        scene=replace(private, instance=other),
                        mission_progress=True,
                        move_from=ENTRY,
                        ground_profile=private.ground_profile,
                    )
                )
                self.assertEqual(self.state(game, role), (TURNED_IN, None, ACCEPTED, {0}, 0))
                self.move(client, ENDPOINT)
                self.assertEqual(self.state(game, role), (TURNED_IN, None, COMPLETED, {0}, 0))
                self.commit(client, REPORT, allowed=False)
                client.send(LEAVE_COPY_SCENE)
                self.scene_transition(client, role, CITY)
                self.commit(client, REPORT, allowed=False)
                client.send(11385, integer(1, REPORT))
                self.scene_transition(client, role, PRIVATE, report_stage=COMPLETED)
                client.send(LEAVE_COPY_SCENE)
                self.scene_transition(client, role, CITY)
                self.assertEqual(self.state(game, role), (TURNED_IN, None, COMPLETED, {0}, 0))
        with self.serve(source, **options) as (web, game):
            web.clock = lambda: now[0]
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.reply(client, 12354)
                self.assignment(client, role, CITY)
                self.assertEqual(self.state(game, role), (TURNED_IN, None, COMPLETED, {0}, 0))
                self.commit(client, REPORT, allowed=False)
                self.move(client, RECIPIENT)
                self.assertIsNone(
                    game.change_mission("second", role, game.missions[REPORT], commit=True, contact_scene=source)
                )
                self.commit(client, REPORT, allowed=True)
                self.commit(client, REPORT, allowed=False)
                client.send(11385, integer(1, REPORT))
                self.barrier(client)
                self.assertEqual(game.role("local", role)["scene_class"], CITY)
                self.assertEqual(self.state(game, role), (TURNED_IN, None, TURNED_IN, {0}, 11))

    def test_remote_report_requires_registered_public_recipient_and_matching_exit(self):
        """Refuse a mismatched exit destination or an absent public NPC before any play."""
        source, private = escort_scenes()
        for problem in ("missing_actor", "wrong_exit"):
            with self.subTest(problem=problem):
                if problem == "missing_actor":
                    public = replace(source, npcs=(source.npcs[0],))
                    extra = (private,)
                else:
                    public = source
                    other = replace(source, class_id=12, npcs=())
                    extra = (replace(private, exit_to=other.class_id), other)
                with self.assertRaisesRegex(ValueError, "checked public exit recipient"):
                    with self.serve(public, quest=escort_profiles(), extra_scenes=extra):
                        self.fail("Invalid remote report was loaded")
