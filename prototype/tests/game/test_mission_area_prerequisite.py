"""Verify distinct client-area receipts without creating a visible quest or reward."""

import struct
import unittest
from copy import deepcopy

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
from loopback_client import position
from protocol.fixture_fields import integer

from pwm.db import missions as mission_store
from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_missions import (
    ACCEPTED,
    COMPLETED,
    MISSION_ABANDON,
    MISSION_ABANDON_RESULT,
    TURNED_IN,
    parse_missions,
)
from pwm.game.global_shop import SILVER_COIN, wallet_balance
from pwm.game.navigation import PoleGrid

CITY, PRIVATE, PRIOR, STEP, NEXT = 11, 185, 7621, 7622, 7623
SPAWN = (0.25, 2.5, 0.25)
POINTS = ((1.25, 2.5, 0.25), (2.25, 2.5, 0.25), (3.25, 2.5, 0.25))
RECIPIENT = (3.75, 2.5, 0.25)


def profiles():
    """Define a manual private journey gated by a three-area client step."""
    return [
        {
            "scene_class": CITY,
            "mission_id": PRIOR,
            "npc": {"data_id": 602, "position": list(SPAWN), "radius": 0.2},
            "action": {"complete_on_accept": True},
        },
        {
            "scene_class": CITY,
            "mission_id": NEXT,
            "npc": {"data_id": 603, "position": list(RECIPIENT), "radius": 0.2},
            "action": {"arrival_scene": PRIVATE},
            "area_prerequisite": {
                "area_mission_id": STEP,
                "scene_class": CITY,
                "areas": [{"position": list(point), "radius": 0.2} for point in POINTS],
            },
            "silver": 11,
        },
    ]


def scenes():
    """Return a grounded public source and its private journey destination."""
    floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 4.0, 0.5, 0.0, 8, 1) + floor * 8)
    return (
        Scene(
            CITY,
            SPAWN,
            ground=ground,
            require_ground_contact=True,
            npcs=(SceneNpc(6002, 602, SPAWN, 1, 0), SceneNpc(6003, 603, RECIPIENT, 1, 0)),
        ),
        Scene(PRIVATE, SPAWN, ground=ground, require_ground_contact=True, exit_to=CITY, arrival_only=True),
    )


@pytest.mark.parametrize("count", [1, 2, 3])
def test_area_profile_preserves_target_order(count):
    """Keep the explicit client target slots for each supported area count."""
    plan = profiles()
    plan[-1]["area_prerequisite"]["areas"] = plan[-1]["area_prerequisite"]["areas"][:count]
    parsed = parse_missions(plan)[NEXT]
    assert tuple(area.position for area in parsed.area_prerequisite.areas) == POINTS[:count]


@pytest.mark.parametrize(
    "problem",
    ["duplicate", "overlap", "too_many", "wrong_scene", "collision", "no_parent", "automatic", "duplicate_step"],
)
def test_area_profile_rejects_ambiguous_gates(problem):
    """Reject reused IDs, overlapping points and nonmanual successor admission.

    Args:
        problem: Invalid area or admission field.
    """
    plan = profiles()
    quest, step = plan[-1], plan[-1]["area_prerequisite"]
    if problem == "duplicate":
        step["areas"][1] = deepcopy(step["areas"][0])
    elif problem == "overlap":
        step["areas"][0]["radius"] = 1.0
    elif problem == "too_many":
        step["areas"].append({"position": [0, 2.5, 0.25], "radius": 0.1})
    elif problem == "wrong_scene":
        step["scene_class"] = PRIVATE
    elif problem == "collision":
        step["area_mission_id"] = PRIOR
    elif problem == "no_parent":
        quest["prerequisite_id"] = None
    elif problem == "automatic":
        plan[0]["auto_accept_next"] = NEXT
    else:
        plan.append(deepcopy(quest) | {"mission_id": NEXT + 1, "prerequisite_id": PRIOR})
    with pytest.raises(ValueError):
        parse_missions(plan)


class MissionAreaPrerequisiteTest(unittest.TestCase):
    """Exercise the local area prerequisite through the native TCP dispatcher."""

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
        """Move to a checked area without submitting an action."""
        client.send(13032, position(point))
        self.barrier(client)

    def action(self, client, index, state=COMPLETED):
        """Send the explicit existing state request for a client area."""
        fields = integer(1, STEP) + (integer(2, index) if index is not None else b"") + integer(3, state)
        client.send(12040, fields)
        self.barrier(client)

    def state(self, game, role):
        """Read both server mission progress and distinct client evidence."""
        with game.world.transaction() as database:
            return (
                mission_store.mission_stage(database, role, STEP),
                mission_store.mission_stage(database, role, NEXT),
                set(mission_store.area_receipts(database, role, STEP)),
            )

    def silver(self, game, role):
        """Read the actual wallet independent of mission state."""
        with game.world.transaction() as database:
            return wallet_balance(database, role, SILVER_COIN, 0)

    def test_explicit_area_actions_survive_restart_and_gate_private_arrival(self):
        """Count three unique owned actions only, then use the ordinary arrival and reward path."""
        source, private = scenes()
        options = dict(quest=profiles(), extra_scenes=(private,), starting_stats=fixture.LAB_STARTING_STATS)
        options["quest"][-1]["can_abandon"] = True
        with self.serve(source, **options) as (web, game):
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "AreaOwner")
                self.assignment(client, role, CITY)
                self.move(client, POINTS[0])
                self.action(client, 0)
                self.assertEqual(self.state(game, role), (None, None, set()))
                self.move(client, SPAWN)
                client.send(11257, integer(1, PRIOR))
                self.reply(client, 10482)
                client.send(12895, integer(1, PRIOR))
                self.assertEqual(self.reply(client, 12550), {1: PRIOR, 2: 1})
                self.move(client, RECIPIENT)
                client.send(11257, integer(1, NEXT))
                self.assertEqual(self.reply(client, 10482), {2: 0})
                client.send(12895, integer(1, NEXT))
                self.assertEqual(self.reply(client, 12550), {1: NEXT, 2: 0})
                self.move(client, POINTS[0])
                self.assertEqual(self.state(game, role), (None, None, set()))
                self.action(client, None)
                self.action(client, 3)
                self.action(client, 1)
                self.action(client, 0, ACCEPTED)
                self.assertEqual(self.state(game, role), (None, None, set()))
                self.action(client, 0)
                self.action(client, 0)
                self.assertEqual(self.state(game, role), (None, None, {0}))
            with self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as client:
                self.take(client, 10003)
                other = self.create(client, "AreaWitness")
                self.assignment(client, other, CITY)
                self.move(client, POINTS[1])
                self.action(client, 1)
                self.assertEqual(self.state(game, other), (None, None, set()))
                self.assertEqual(self.state(game, role), (None, None, {0}))
        with self.serve(source, **options) as (web, game):
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.reply(client, 12354)
                self.assignment(client, role, CITY)
                self.assertEqual(self.state(game, role), (None, None, {0}))
                for index in (2, 1):
                    self.move(client, POINTS[index])
                    self.action(client, index)
                self.assertEqual(self.state(game, role), (None, None, {0, 1, 2}))
                self.assertEqual(self.silver(game, role), 0)
                changed = profiles()
                changed[-1]["area_prerequisite"]["areas"][0]["radius"] = 0.1
                with game.world.transaction() as database:
                    self.assertFalse(parse_missions(changed)[NEXT].area_met(database, role))
                self.move(client, RECIPIENT)
                client.send(11257, integer(1, NEXT))
                self.assertEqual(self.reply(client, 10482)[2], 1)
                self.assertEqual(self.state(game, role), (None, ACCEPTED, {0, 1, 2}))
                client.send(MISSION_ABANDON, integer(1, NEXT))
                self.assertEqual(self.reply(client, MISSION_ABANDON_RESULT), {1: NEXT, 2: 1})
                self.assertEqual(self.state(game, role), (None, None, {0, 1, 2}))
                self.assertEqual(self.silver(game, role), 0)
                client.send(11257, integer(1, NEXT))
                self.assertEqual(self.reply(client, 10482)[2], 1)
                client.send(11385, integer(1, NEXT))

                def refuse_late_abandonment():
                    """Keep the saved arrival even before the client acknowledges the map."""
                    with game.world.transaction(write=True) as database:
                        self.assertFalse(game.missions[NEXT].abandon(database, "local", role))
                        self.assertEqual(mission_store.mission_arrival(database, role, NEXT), PRIVATE)
                        self.assertEqual(mission_store.mission_stage(database, role, NEXT), ACCEPTED)

                self.assignment(client, role, PRIVATE, before_ack=refuse_late_abandonment)
                self.action(client, 0)
                self.assertEqual(self.state(game, role), (None, TURNED_IN, {0, 1, 2}))
                self.assertEqual(self.silver(game, role), 11)
                client.send(12895, integer(1, NEXT))
                self.assertEqual(self.reply(client, 12550), {1: NEXT, 2: 0})
                client.send(11257, integer(1, STEP))
                self.assertEqual(self.reply(client, 10482), {2: 0})
                self.assertEqual(self.state(game, role), (None, TURNED_IN, {0, 1, 2}))
                self.assertEqual(self.silver(game, role), 11)
