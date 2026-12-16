"""Join the documented campaign transitions on an authored TCP test map."""

import struct
import unittest
from contextlib import closing
from functools import partial
from time import monotonic
from unittest.mock import patch

import test_global_game as fixture
import test_global_practice as practice_fixture

from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_missions import ACCEPTED, COMPLETED, TURNED_IN, WAIT_ENTER_COPY_SCENE
from pwm.game.navigation import PoleGrid
from pwm.protocol.global_wire import integer, scalar_fields

JUMP_LOWER = (2.25, 2.5, 0.25)
JUMP_UPPER = (0.25, 6.0, 0.25)
JUMP_LEDGE = (0.25, 5.75, 0.25)
JUMP_CELLS = (
    [struct.pack("<IBBHH", 0, 1, 0, 600, 550)]
    + [struct.pack("<IBB", 0, 0, 0)] * 3
    + [struct.pack("<IBBHH", 0, 1, 0, 250, 200)]
)


def jump_point(point, reflect_at):
    """Project the fixture point onto its original or reflected X coordinate.

    Args:
        point: Original three-dimensional fixture point.
        reflect_at: Optional sum of the original and reflected X coordinates.

    Returns:
        The projected point in the combined terrain.
    """
    x, y, z = point
    return (reflect_at - x if reflect_at is not None else x, y, z)


def assert_landing(test, client, role, serial, replies, *, reflect_at=None):
    """Replay the authored airborne reports and check the committed ground move.

    Args:
        test: Test case supplying the packet assertions.
        client: Connected TCP client.
        role: Character sending the movement.
        serial: Movement sequence issued after the portal.
        replies: Function collecting packets through a heartbeat.
        reflect_at: Optional sum of the old and new X coordinates.
    """
    phases = ((1, 1), (1, 2), (2, 1), (3, 1), (3, 2), (3, 3), (3, 4), (3, 5), (0, 0))
    takeoff = (JUMP_LEDGE[0] + 0.015625, 6.0, JUMP_LEDGE[2])
    points = (
        takeoff,
        takeoff,
        (0.75, 5.75, 0.25),
        (1.0, 5.25, 0.25),
        (1.25, 4.75, 0.25),
        (1.5, 4.25, 0.25),
        (2.25, 3.75, 0.25),
        JUMP_LOWER,
        JUMP_LOWER,
    )
    elapsed = (0, 0, 0.25, 0.375, 0.5, 0.625, 0.75, 0.78125, 0.90625)
    walking = integer(4, 1) + integer(6, serial)
    direction = -1 if reflect_at is not None else 1
    now = monotonic()
    with patch("pwm.game.global_game.monotonic", lambda: now):
        client.send(13032, fixture.position(jump_point(JUMP_LEDGE, reflect_at)) + walking)
        test.assertNotIn(10049, dict(replies(client)))
        for index, ((times, section), point, seconds) in enumerate(zip(phases, points, elapsed, strict=True)):
            now += 0.125
            if index < 2:
                motion = (0, 0, 0, index / 3)
            elif index == 7:
                motion = (0, 0, 0, 0.03125)
            else:
                motion = (direction * 0.25, 0, 0, 0.125)
            client.send(
                12027,
                integer(1, times)
                + fixture.position(jump_point(point, reflect_at), 2)
                + fixture.position((27 + seconds,), 5)
                + integer(6, section)
                + fixture.position(motion, 7),
            )
            ack = dict(scalar_fields(dict(replies(client))[11101]))
            test.assertEqual((ack[1], ack[2], ack[7]), (role, times, section))
        client.send(13032, fixture.position(jump_point(JUMP_LOWER, reflect_at)) + walking)
        test.assertNotIn(10049, dict(replies(client)))


class CampaignRouteTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice_fixture.GlobalPracticeTest.replies
    assert_mission_entry = fixture.GlobalGameTest.assert_mission_entry

    def test_dialog_copy_and_jump_form_one_route_across_restart(self):
        introduction, guard, clues, battle, jump, report = range(7050, 7056)
        scene_id, copy_id, portal, cutscene, target, skill, reward = range(9040, 9047)
        spawn, tracks = (2.125, 2.5, 0.25), (2.375, 2.5, 0.25)
        lower, upper = JUMP_LOWER, JUMP_UPPER
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 2.5, 0.5, 0.0, 5, 1) + b"".join(JUMP_CELLS))
        scene = Scene(
            scene_id,
            spawn,
            ground=ground,
            require_ground_contact=True,
            practice_jump=True,
            mission_portal={
                "portal_id": portal,
                "mission_id": jump,
                "source": list(lower),
                "radius": 0.1,
                "destination": list(upper),
            },
            jump_landing={
                "mission_id": jump,
                "departure": list(upper),
                "departure_radius": 0.375,
                "landing": list(lower),
                "landing_radius": 0.1,
            },
        )
        copy = Scene(
            copy_id,
            lower,
            ground=ground,
            require_ground_contact=True,
            exit_to=scene_id,
            environment_id=9,
            npcs=(SceneNpc(target, 9050, lower, 3, 1),),
        )
        guide = {"data_id": 9051, "position": list(spawn), "radius": 0.1}
        at_tracks = {"position": list(tracks), "radius": 0.1}
        at_guard = {"data_id": 9052, "position": list(lower), "radius": 0.1}
        ready = {"complete_on_accept": True}
        route = [
            dict(mission_id=introduction, npc=guide, action=ready, auto_accept_next=guard),
            dict(mission_id=guard, prerequisite_id=introduction, npc=None, turn_in_npc=guide, action=ready),
            dict(
                mission_id=clues,
                prerequisite_id=guard,
                npc=guide,
                turn_in_npc=at_tracks,
                action=at_tracks | {"requires_interaction": True},
            ),
            dict(
                mission_id=battle,
                prerequisite_id=clues,
                npc=at_tracks | {"data_id": 9053},
                turn_in_npc=guide,
                action={
                    "copy_scene": {
                        "scene_class": copy_id,
                        "min_level": 1,
                        "profession": 1,
                        "excluded_missions": [],
                        "return_position": list(tracks),
                        "announce_first_event_on_assignment": True,
                        "events": [{"cutscene": cutscene}],
                        "defeat_targets": [target],
                        "victory_exit_seconds": 5,
                    }
                },
            ),
            dict(
                mission_id=jump,
                prerequisite_id=battle,
                npc=guide,
                turn_in_on_interaction=True,
                auto_accept_next=report,
                action={"position": list(upper), "radius": 0.1, "requires_interaction": True},
            ),
            dict(
                mission_id=report,
                prerequisite_id=jump,
                npc=None,
                turn_in_npc=at_guard,
                action=ready,
                items=[{"item_id": reward, "quantity": 1}],
            ),
        ]
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": skill, "min_level": 1, "damage": 10, "radius": 2.5, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": copy_id, "server_id": target, "hp": 10, "requires_mission": battle}],
        }
        serve = partial(
            self.serve,
            scene,
            extra_scenes=(copy,),
            quest=[dict(step, scene_class=scene_id) for step in route],
            starting_stats=fixture.LAB_STARTING_STATS,
            combat=combat,
            game_factory=partial(GlobalGameServer, scene_players=True),
            bag={"slots": 1, "items": {str(reward): {"max_stack": 10, "bound": True}}},
        )

        def verify_entry(packets, mission_id, stage=ACCEPTED):
            data = dict(scalar_fields(dict(packets)[10482]))
            self.assert_mission_entry(data[1], mission_id, stage)
            self.assertEqual(data[2], 1)

        def accept(client, mission_id, *, allowed=True):
            client.send(11257, integer(1, mission_id))
            packets = self.replies(client)
            if allowed:
                verify_entry(packets, mission_id)
            else:
                self.assertEqual(dict(scalar_fields(dict(packets)[10482])), {2: 0})

        def turn_in(client, mission_id, *, allowed=True):
            client.send(12895, integer(1, mission_id))
            packets = self.replies(client)
            self.assertEqual(dict(scalar_fields(dict(packets)[12550])), {1: mission_id, 2: int(allowed)})
            return packets

        def interact(client, mission_id):
            client.send(12040, integer(1, mission_id) + integer(2, 0) + integer(3, COMPLETED))
            return self.replies(client)

        def walk(client, destination, serial):
            client.send(13032, fixture.position(destination) + integer(4, 1) + integer(6, serial))
            self.assertNotIn(10049, dict(self.replies(client)))

        def acknowledge(client):
            client.send(10276, integer(1, 1))
            return dict(self.replies(client))

        def saved(database, role):
            stages = database.execute(
                """
                SELECT mission_id, stage FROM global_missions WHERE character_id = ? ORDER BY mission_id
            """,
                (role,),
            ).fetchall()
            items = database.execute(
                """
                SELECT item_id, quantity FROM global_bag WHERE character_id = ? ORDER BY item_id
            """,
                (role,),
            ).fetchall()
            return [tuple(row) for row in stages], [tuple(row) for row in items]

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: 10000
            self.take(client, 10003)
            role = self.create(client, "LinkedCampaign")
            self.assertEqual(self.read_scene(client, role, class_id=scene_id), spawn)
            serial = dict(scalar_fields(acknowledge(client)[11804]))[1]
            accept(client, introduction)
            verify_entry(turn_in(client, introduction), guard)
            accept(client, clues, allowed=False)
            turn_in(client, guard)
            accept(client, clues)
            walk(client, tracks, serial)
            accept(client, battle, allowed=False)
            completed = dict(scalar_fields(dict(interact(client, clues))[11827]))
            self.assertEqual(completed, {1: clues, 2: 0, 3: COMPLETED})
            accept(client, battle, allowed=False)
            turn_in(client, clues)

            client.send(11257, integer(1, battle))
            self.assert_mission_entry(self.take(client, 10482)[1], battle, ACCEPTED)
            for stage in (ACCEPTED, WAIT_ENTER_COPY_SCENE):
                self.assertEqual(self.take(client, 11827), {1: battle, 2: 0, 3: stage})
            self.assertEqual(self.read_scene(client, role, class_id=copy_id, include_config=False), lower)
            self.assertEqual(self.take(client, 11370), {1: cutscene})
            self.assertEqual(self.take(client, 11827), {1: battle, 2: 0, 3: ACCEPTED})
            self.assertNotIn(10870, acknowledge(client))
            attack = integer(1, skill) + integer(2, target)
            client.send(12890, attack)
            self.assertNotIn(10672, dict(self.replies(client)))
            client.send(11841, integer(1, cutscene))
            self.assertIn(10870, dict(self.replies(client)))
            client.send(12890, attack)
            self.assertIn(11977, dict(self.replies(client)))
            with closing(web.connect()) as database:
                self.assertEqual(
                    saved(database, role),
                    ([(step, TURNED_IN) for step in (introduction, guard, clues)] + [(battle, ACCEPTED)], []),
                )

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: 10005
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.assertEqual(self.read_scene(client, role, class_id=scene_id), tracks)
            restored = acknowledge(client)
            serial = dict(scalar_fields(restored[11804]))[1]
            snapshot = dict(scalar_fields(restored[11306]))
            self.assert_mission_entry(snapshot[1], battle, COMPLETED)
            walk(client, spawn, serial)
            accept(client, jump, allowed=False)
            turn_in(client, battle)
            accept(client, jump)
            self.assertNotIn(12550, dict(interact(client, jump)))
            walk(client, lower, serial)
            client.send(11800, integer(1, portal))
            forced = self.take_body(client, 12856)
            self.assertEqual(forced, integer(1, role) + fixture.position(upper, 2) + integer(5, 0) + integer(6, -1))
            serial = self.take(client, 11804)[1]
            verify_entry(interact(client, jump), report)
            turn_in(client, report, allowed=False)
            assert_landing(self, client, role, serial, self.replies)
            turn_in(client, report)
            turn_in(client, report, allowed=False)
            with closing(web.connect()) as database:
                self.assertEqual(
                    saved(database, role),
                    ([(step, TURNED_IN) for step in range(introduction, report + 1)], [(reward, 1)]),
                )
