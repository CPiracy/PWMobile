"""Exercise authoritative timed pickup prerequisites through the native mission dispatcher."""

import sqlite3
import struct
import unittest
from contextlib import closing
from copy import deepcopy
from dataclasses import replace

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
from loopback_client import position
from protocol.fixture_fields import integer

from pwm.db import missions as mission_store
from pwm.game.global_game import MissionPortal, Scene, SceneNpc
from pwm.game.global_missions import (
    ACCEPTED,
    COMPLETED,
    TURNED_IN,
    MissionArea,
    parse_missions,
    validate_arrival_scene,
    validate_pickup_scene,
)
from pwm.game.navigation import PoleGrid

CITY, PRIOR, HIDDEN, NEXT = 11, 7621, 7622, 7623
SPAWN, RECIPIENT = (0.25, 2.5, 0.25), (3.25, 2.5, 0.25)
POINTS = ((1.25, 2.5, 0.25), (2.25, 2.5, 0.25), (2.75, 2.5, 0.25))
OBJECTS = (298, 299, 300)


def profiles(automatic):
    """Describe a one-target gathering step or a manual three-target prerequisite.

    Args:
        automatic: Whether the parent immediately assigns the next dialogue.

    Returns:
        Ordered profile with a hidden pickup step and its owning mission.
    """
    objects = [
        {"object_id": object_id, "position": list(point), "radius": 0.2, "seconds": 1 if automatic else 2}
        for object_id, point in zip(OBJECTS, POINTS, strict=True)
    ]
    prior = {
        "scene_class": CITY,
        "mission_id": PRIOR,
        "npc": {"data_id": 602, "position": list(SPAWN), "radius": 0.2},
        "action": {"complete_on_accept": True},
    }
    delivery = {"data_id": 603, "position": list(RECIPIENT), "radius": 0.2}
    if automatic:
        prior["auto_accept_next"] = NEXT
    targets = (
        [{"count": 3, "objects": objects}] if automatic else [{"count": 1, "objects": [entry]} for entry in objects]
    )
    return [
        prior,
        {
            "scene_class": CITY,
            "mission_id": NEXT,
            "npc": None if automatic else delivery,
            "turn_in_npc": delivery,
            "action": {"speak": True} if automatic else {"complete_on_accept": True},
            "pickup_prerequisite": {"pickup_mission_id": HIDDEN, "scene_class": CITY, "targets": targets},
            "silver": 11,
        },
    ]


def test_pickup_departure_area_requires_collection_in_the_source_scene():
    """Permit a contact without an actor only for an arrival bound to a local pickup."""
    plan = profiles(False)
    departure = plan[-1]
    del departure["turn_in_npc"]
    departure.update(npc={"position": list(RECIPIENT), "radius": 0.5}, action={"arrival_scene": 185})
    mission = parse_missions(plan)[NEXT]
    assert mission.arrival_scene == 185 and mission.npc.data_id is None
    assert mission.npc.area.position == RECIPIENT and not mission.abandonable
    departure["pickup_prerequisite"]["scene_class"] = 185
    with pytest.raises(ValueError):
        parse_missions(plan)
    del departure["pickup_prerequisite"]
    with pytest.raises(ValueError):
        parse_missions(plan)


def test_pickup_journey_can_return_to_its_own_city_with_a_quest_portal():
    """Keep local quest portals separate from permission to return to the same city."""
    plan = profiles(False)
    departure = plan[-1]
    del departure["turn_in_npc"]
    departure.update(npc={"position": list(RECIPIENT), "radius": 0.5}, action={"arrival_scene": 185})
    mission = parse_missions(plan)[NEXT]
    portal = MissionPortal(1, PRIOR, MissionArea(POINTS[0], 0.2), POINTS[2])
    source = replace(flat_scene(), mission_portal=portal)
    destination = Scene(185, SPAWN, ground=source.ground, require_ground_contact=True, exit_to=CITY, arrival_only=True)
    validate_arrival_scene(mission, {CITY: source, 185: destination})
    assert source.supports_public_return and not source.supports_public_recovery
    with pytest.raises(ValueError):
        validate_arrival_scene(
            mission, {CITY: source, 185: replace(destination, exit_to=12), 12: replace(source, class_id=12)}
        )


def flat_scene():
    """Place the two contacts and three pickup areas on checked terrain."""
    floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 4.0, 0.5, 0.0, 8, 1) + floor * 8)
    return Scene(
        CITY,
        SPAWN,
        ground=ground,
        require_ground_contact=True,
        npcs=(SceneNpc(6002, 602, SPAWN, 1, 0), SceneNpc(6003, 603, RECIPIENT, 1, 0)),
    )


@pytest.mark.parametrize(
    "problem",
    ["duplicate", "too_many", "boolean_seconds", "bad_target_count", "collision", "no_parent", "repeated_step"],
)
def test_pickup_profile_rejects_ambiguous_or_unreachable_requirements(problem):
    """Reject malformed pickup definitions before publishing any missions."""
    quests = deepcopy(profiles(False))
    quest = quests[-1]
    pickup = quest["pickup_prerequisite"]
    if problem == "duplicate":
        pickup["targets"][1]["objects"][0]["object_id"] = OBJECTS[0]
    elif problem == "too_many":
        pickup["targets"][0]["count"] = 2
    elif problem == "boolean_seconds":
        pickup["targets"][0]["objects"][0]["seconds"] = True
    elif problem == "bad_target_count":
        pickup["targets"].append(deepcopy(pickup["targets"][0]))
    elif problem == "collision":
        pickup["pickup_mission_id"] = PRIOR
    elif problem == "no_parent":
        quest["prerequisite_id"] = None
    elif problem == "repeated_step":
        other = deepcopy(quest)
        other["mission_id"] += 1
        other["prerequisite_id"] = PRIOR
        quests.append(other)
    with pytest.raises(ValueError):
        parse_missions(quests)


@pytest.mark.parametrize("problem", ["missing_scene", "ground"])
def test_pickup_profile_requires_a_reachable_scene(problem):
    """Reject pickup definitions pointing outside the registered checked ground."""
    quests = profiles(True)
    pickup = quests[-1]["pickup_prerequisite"]
    if problem == "missing_scene":
        pickup["scene_class"] = 42
    else:
        pickup["targets"][0]["objects"][0]["position"][1] = 100
    with pytest.raises(ValueError):
        validate_pickup_scene(parse_missions(quests)[NEXT], {CITY: flat_scene()})


class MissionPickupTest(unittest.TestCase):
    """Check timed, durable pickups without granting a fictitious inventory item."""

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

    def send_pickup(self, client, target, state):
        """Submit one explicit pickup action and wait for server processing."""
        client.send(12040, integer(1, HIDDEN) + integer(2, target) + integer(3, state))
        self.barrier(client)

    def send_move(self, client, point):
        """Move to a checked point and wait for the persisted position."""
        client.send(13032, position(point))
        self.barrier(client)

    def state(self, game, role):
        """Read the real mission stage and durable object receipts."""
        with game.world.transaction() as database:
            return (
                mission_store.mission_stage(database, role, NEXT),
                set(mission_store.pickup_receipts(database, role, HIDDEN)),
            )

    def test_timed_pickup_gate_requires_three_distinct_objects_and_survives_reconnect(self):
        """Keep an automatic dialogue active until all objects are collected honestly."""
        options = {"quest": profiles(True), "starting_stats": fixture.LAB_STARTING_STATS}
        now = [1000.0]
        speech = integer(1, NEXT) + integer(3, 3) + integer(4, 6003)
        with self.serve(flat_scene(), **options) as (web, game):
            web.clock = lambda: now[0]
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "GatherRole")
                self.assignment(client, role, CITY)
                self.send_move(client, POINTS[0])
                self.send_pickup(client, 0, ACCEPTED)
                now[0] += 2
                self.send_pickup(client, 0, COMPLETED)
                self.assertEqual(self.state(game, role), (None, set()))
                self.send_move(client, SPAWN)
                client.send(11257, integer(1, PRIOR))
                self.reply(client, 10482)
                client.send(12895, integer(1, PRIOR))
                self.assertEqual(self.reply(client, 12550), {1: PRIOR, 2: 1})
                self.assertEqual(self.state(game, role), (ACCEPTED, set()))

                self.send_move(client, RECIPIENT)
                client.send(10254, speech)
                self.barrier(client)
                client.send(12895, integer(1, NEXT))
                self.assertEqual(self.reply(client, 12550), {1: NEXT, 2: 0})
                self.assertEqual(self.state(game, role), (ACCEPTED, set()))
                self.send_pickup(client, 0, ACCEPTED)
                now[0] += 2
                self.send_move(client, POINTS[0])
                self.send_pickup(client, 0, COMPLETED)
                self.assertEqual(self.state(game, role), (ACCEPTED, set()))
                self.send_pickup(client, 0, ACCEPTED)
                now[0] += 0.5
                self.send_pickup(client, 0, COMPLETED)
                self.assertEqual(self.state(game, role), (ACCEPTED, set()))
                self.send_pickup(client, 0, ACCEPTED)
                now[0] += 0.5
                self.send_pickup(client, 0, COMPLETED)
                self.assertEqual(self.state(game, role), (ACCEPTED, {298}))
                self.send_pickup(client, 0, ACCEPTED)
                now[0] += 2
                self.send_pickup(client, 0, COMPLETED)
                self.assertEqual(self.state(game, role), (ACCEPTED, {298}))
                self.send_move(client, POINTS[1])
                self.send_pickup(client, 0, ACCEPTED)
                self.send_move(client, POINTS[2])
                self.send_move(client, POINTS[1])
                now[0] += 2
                self.send_pickup(client, 0, COMPLETED)
                self.assertEqual(self.state(game, role), (ACCEPTED, {298}))
                self.send_pickup(client, 0, ACCEPTED)

        with self.serve(flat_scene(), **options) as (web, game):
            web.clock = lambda: now[0]
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.reply(client, 12354)
                self.assignment(client, role, CITY)
                now[0] += 2
                self.send_pickup(client, 0, COMPLETED)
                self.assertEqual(self.state(game, role), (ACCEPTED, {298}))
                self.send_pickup(client, 0, ACCEPTED)
                now[0] += 1
                with closing(sqlite3.connect(self.database)) as database, database:
                    database.execute(
                        "CREATE TRIGGER reject_pickup BEFORE INSERT ON global_mission_pickups "
                        "BEGIN SELECT RAISE(ABORT, 'pickup rejected'); END"
                    )
                self.send_pickup(client, 0, COMPLETED)
                self.assertEqual(self.state(game, role), (ACCEPTED, {298}))
                with closing(sqlite3.connect(self.database)) as database, database:
                    database.execute("DROP TRIGGER reject_pickup")
                self.send_pickup(client, 0, COMPLETED)
                self.assertEqual(self.state(game, role), (ACCEPTED, {298}))
                self.send_pickup(client, 0, ACCEPTED)
                now[0] += 1
                self.send_pickup(client, 0, COMPLETED)
                self.assertEqual(self.state(game, role), (ACCEPTED, {298, 299}))
                self.send_move(client, POINTS[2])
                self.send_pickup(client, 0, ACCEPTED)
                now[0] += 1
                self.send_pickup(client, 0, COMPLETED)
                self.assertEqual(self.state(game, role), (ACCEPTED, set(OBJECTS)))
                self.send_move(client, RECIPIENT)
                client.send(10254, speech)
                self.assertEqual(self.reply(client, 11827), {1: NEXT, 2: 0, 3: COMPLETED})
                client.send(12895, integer(1, NEXT))
                self.assertEqual(self.reply(client, 12550), {1: NEXT, 2: 1})
                self.assertEqual(self.state(game, role), (TURNED_IN, set(OBJECTS)))
                client.send(12895, integer(1, NEXT))
                self.assertEqual(self.reply(client, 12550), {1: NEXT, 2: 0})

    def test_airborne_pickup_uses_timed_contact_from_supported_floor(self):
        """Collect the original object from the floor without moving its authored center."""
        now = [1000.0]
        quests = profiles(True)
        obj = quests[-1]["pickup_prerequisite"]["targets"][0]["objects"][0]
        obj["position"][1] = 3.01
        obj["radius"] = 0.55
        scene = flat_scene()
        with self.serve(scene, quest=quests) as (web, game):
            web.clock = lambda: now[0]
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "ElevatedGather")
                self.assignment(client, role, CITY)
                client.send(11257, integer(1, PRIOR))
                self.reply(client, 10482)
                client.send(12895, integer(1, PRIOR))
                self.assertEqual(self.reply(client, 12550), {1: PRIOR, 2: 1})
                self.send_pickup(client, 0, ACCEPTED)
                now[0] += 1
                self.send_pickup(client, 0, COMPLETED)
                self.assertEqual(self.state(game, role), (ACCEPTED, set()))
                self.send_move(client, POINTS[0])
                self.send_pickup(client, 0, ACCEPTED)
                now[0] += 1
                self.send_pickup(client, 0, COMPLETED)
                self.assertEqual(self.state(game, role), (ACCEPTED, {298}))

    def test_manual_accept_requires_each_of_the_three_target_groups(self):
        """Allow verified collection before a manual mission becomes accepted."""
        now = [1000.0]
        with self.serve(flat_scene(), quest=profiles(False)) as (web, game):
            web.clock = lambda: now[0]
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "ManualGather")
                self.assignment(client, role, CITY)
                client.send(11257, integer(1, PRIOR))
                self.reply(client, 10482)
                client.send(12895, integer(1, PRIOR))
                self.assertEqual(self.reply(client, 12550), {1: PRIOR, 2: 1})
                self.send_move(client, RECIPIENT)
                client.send(11257, integer(1, NEXT))
                self.assertEqual(self.reply(client, 10482), {2: 0})
                self.send_move(client, POINTS[0])
                self.send_pickup(client, 1, ACCEPTED)
                now[0] += 2
                self.send_pickup(client, 1, COMPLETED)
                self.assertEqual(self.state(game, role), (None, set()))
                for index, point in enumerate(POINTS):
                    self.send_move(client, point)
                    self.send_pickup(client, index, ACCEPTED)
                    now[0] += 2
                    self.send_pickup(client, index, COMPLETED)
                    self.assertEqual(self.state(game, role), (None, set(OBJECTS[: index + 1])))
                self.send_move(client, RECIPIENT)
                client.send(11257, integer(1, NEXT))
                self.assertEqual(self.reply(client, 10482)[2], 1)
                self.assertEqual(self.state(game, role), (COMPLETED, set(OBJECTS)))
