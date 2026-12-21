"""Exercise an automatically accepted copy over the Global TCP listener."""

import struct
import unittest

import test_global_game as fixture
from loopback_client import pending_packets
from protocol.fixture_fields import integer, scalar_fields

from pwm.config.quests import Instance
from pwm.db import missions as mission_store
from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_missions import ACCEPTED, WAIT_ENTER_COPY_SCENE, parse_missions
from pwm.game.navigation import PoleGrid


class AutoCopyEntryTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    flush_commands = fixture.GlobalGameTest.flush_commands
    assert_mission_entry = fixture.GlobalGameTest.assert_mission_entry

    def test_follow_up_waits_for_copy_entry_and_restores_the_assigned_layer(self):
        """Keep the existing unrestricted automatic route."""
        self.check_follow_up_copy_entry(restricted=False)

    def test_automatic_copy_entry_requires_its_separately_configured_area(self):
        """Enter only at the separately authored lower-layer approach point."""
        self.check_follow_up_copy_entry(restricted=True)

    def test_client_invitation_delays_battle_entry_and_refuses_another_profession(self):
        """Keep admission tied to the invited profession after a shared prerequisite and restart."""
        source_id, copy_id, first_id, next_id = 9011, 9012, 7621, 7622
        spawn, arrival = (0.25, 2.5, 0.25), (0.75, 2.5, 0.25)
        floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 10.0, 2, 1) + floor * 2)
        source = Scene(source_id, spawn, ground=ground, require_ground_contact=True)
        target = SceneNpc(9013, 991, arrival, 1, 3)
        destination = Scene(
            copy_id, arrival, ground=ground, require_ground_contact=True, exit_to=source_id, npcs=(target,)
        )
        npc = {"data_id": 602, "position": list(spawn), "radius": 0.2}
        predecessor = {
            "scene_class": source_id,
            "mission_id": first_id,
            "npc": npc,
            "action": {"complete_on_accept": True},
        }
        follow_up = {
            "scene_class": source_id,
            "mission_id": next_id,
            "prerequisite_id": first_id,
            "npc": None,
            "turn_in_npc": npc,
            "client_accept": {"logic_id": 502, "min_level": 1, "profession": 1},
            "action": {
                "copy_scene": {
                    "scene_class": copy_id,
                    "min_level": 1,
                    "profession": 1,
                    "excluded_missions": [],
                    "defeat_targets": [target.server_id],
                    "return_position": list(spawn),
                }
            },
        }
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": 9014, "min_level": 1, "damage": 10, "radius": 1.5, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": copy_id, "server_id": target.server_id, "hp": 10, "requires_mission": next_id}],
        }
        options = dict(extra_scenes=(destination,), quest=[predecessor, follow_up], combat=combat)
        first, next_mission = integer(1, first_id), integer(1, next_id)

        def reply(client, expected):
            """Drain preceding scene updates and decode the requested response."""
            for opcode, payload in pending_packets(client, expected):
                if opcode == expected:
                    return dict(scalar_fields(payload))
            self.fail(f"Missing response {expected}")

        with self.serve(source, **options) as (web, game):
            for key, job, name in ((fixture.TEST_KEY, 1, "InviteAllowed"), (fixture.OTHER_KEY, 2, "InviteDenied")):
                with self.connect(game, self.ticket(web, key)[1]) as client:
                    self.take(client, 10003)
                    role = self.create(client, name, profession=job)
                    self.read_scene(client, role, class_id=source_id)
                    client.send(10276, integer(1, 1))
                    client.send(1)
                    reply(client, 2)
                    client.send(11257, next_mission)
                    self.assertEqual(reply(client, 10482), {2: 0})
                    client.send(11257, first)
                    self.assert_mission_entry(reply(client, 10482)[1], first_id, ACCEPTED)
                    client.send(12895, first)
                    self.assertEqual(reply(client, 12550), {1: first_id, 2: 1})
                    client.send(11257, next_mission)
                    accepted = reply(client, 10482)
                    if job == 1:
                        self.assert_mission_entry(accepted[1], next_id, WAIT_ENTER_COPY_SCENE)
                        self.assertEqual(game.role("local", role)["scene_class"], source_id)
                        invited = role
                    else:
                        self.assertEqual(accepted, {2: 0})
                        client.send(11385, next_mission)
                        client.send(1)
                        reply(client, 2)
                        with web.transaction() as database:
                            self.assertIsNone(mission_store.mission_stage(database, role, next_id))

        with self.serve(source, **options) as (web, game):
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, invited))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, invited, class_id=source_id), spawn)
                client.send(10276, integer(1, 1))
                self.assert_mission_entry(reply(client, 11306)[1], next_id, WAIT_ENTER_COPY_SCENE)
                client.send(11385, next_mission)
                self.assertEqual(reply(client, 11827), {1: next_id, 2: 0, 3: ACCEPTED})
                self.assertEqual(self.read_scene(client, invited, class_id=copy_id, include_config=False), arrival)

    def check_follow_up_copy_entry(self, *, restricted):
        """Exercise the same automatic chain with an optional entrance area.

        Args:
            restricted: Whether to configure a separate entrance area.
        """
        source_id, copy_id = 9011, 9012
        first_id, next_id = 7621, 7622
        source_position, copy_position = (0.25, 2.5, 0.25), (0.75, 4.5, 0.25)
        floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        platforms = struct.pack("<IBBHHHH", 0, 2, 0, 250, 200, 450, 400)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 10.0, 2, 1) + floor + platforms)
        source = Scene(source_id, source_position, ground=ground, require_ground_contact=True)
        destination = Scene(copy_id, copy_position, ground=ground, require_ground_contact=True, exit_to=source_id)
        npc = {"data_id": 602, "position": list(source_position), "radius": 0.2}
        predecessor = {
            "scene_class": source_id,
            "mission_id": first_id,
            "npc": npc,
            "action": {"complete_on_accept": True},
            "auto_accept_next": next_id,
        }
        follow_up = {
            "scene_class": source_id,
            "mission_id": next_id,
            "npc": None,
            "turn_in_npc": npc,
            "action": {
                "copy_scene": {"scene_class": copy_id, "min_level": 1, "profession": 1, "excluded_missions": []}
            },
        }
        entrance = (0.75, 2.5, 0.25)
        if restricted:
            route = follow_up["action"]["copy_scene"]
            route["entry_area"] = {"position": list(entrance), "radius": 0.125}
            self.assertEqual(Instance.model_validate(route).model_dump(exclude_none=True), route)
            self.check_entry_area_profile(source, destination, predecessor, follow_up)
        options = dict(extra_scenes=(destination,), quest=[predecessor, follow_up])
        first, next_mission = integer(1, first_id), integer(1, next_id)

        with self.serve(source, **options) as (web, game):
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "AutomaticCopy")
                self.read_scene(client, role, class_id=source_id)
                client.send(10276, integer(1, 1))
                self.take(client, 11306)
                client.send(11385, next_mission)
                self.flush_commands(client)
                client.send(11257, first)
                self.assert_mission_entry(self.take(client, 10482)[1], first_id, ACCEPTED)
                self.take(client, 11827)
                self.take(client, 11827)
                client.send(11385, next_mission)
                self.flush_commands(client)
                client.send(12895, first)
                self.assert_mission_entry(self.take(client, 10482)[1], next_id, WAIT_ENTER_COPY_SCENE)
                self.assertEqual(self.take(client, 12550), {1: first_id, 2: 1})
                client.send(12895, first)
                self.assertEqual(self.take(client, 12550), {1: first_id, 2: 0})
                self.flush_commands(client)
                if restricted:
                    client.send(11385, next_mission)
                    self.flush_commands(client)
                    self.assertEqual(game.role("local", role)["scene_class"], source_id)

        with self.serve(source, **options) as (web, game):
            with self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as client:
                self.take(client, 10003)
                other_role = self.create(client, "OtherCopyRole")
                self.read_scene(client, other_role, class_id=source_id)
                client.send(10276, integer(1, 1))
                self.assertNotIn(1, self.take(client, 11306))
                client.send(11385, next_mission)
                self.flush_commands(client)
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, role, class_id=source_id), source_position)
                client.send(10276, integer(1, 1))
                self.assert_mission_entry(self.take(client, 11306)[1], next_id, WAIT_ENTER_COPY_SCENE)
                if restricted:
                    client.send(11385, next_mission)
                    self.flush_commands(client)
                    row = game.role("local", role)
                    self.assertEqual(
                        (row["scene_class"], tuple(row[axis] for axis in "xyz")), (source_id, source_position)
                    )
                    client.send(13032, fixture.position(entrance))
                    self.flush_commands(client)
                client.send(11385, next_mission)
                self.assertEqual(self.take(client, 11827), {1: next_id, 2: 0, 3: ACCEPTED})
                self.assertEqual(self.read_scene(client, role, class_id=copy_id, include_config=False), copy_position)

        with (
            self.serve(source, **options) as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.assertEqual(self.read_scene(client, role, class_id=copy_id), copy_position)
            client.send(10276, integer(1, 1))
            self.assert_mission_entry(self.take(client, 11306)[1], next_id, ACCEPTED)

    def check_entry_area_profile(self, source, destination, predecessor, follow_up):
        """Reject entrance areas on routes that cannot use a delayed automatic entry.

        Args:
            source: Validated source scene.
            destination: Validated ordinary mission copy.
            predecessor: Automatic prerequisite mission profile.
            follow_up: Automatic mission copy profile with a valid entrance area.
        """
        route = follow_up["action"]["copy_scene"]

        def changed_route(**fields):
            """Return a follow-up with the specified copy profile fields changed."""
            return follow_up | {"action": {"copy_scene": route | fields}}

        for area in (None, {"position": [0, 0, 0]}, {"position": [0, 0, 0], "radius": 0}):
            with self.subTest(area=area), self.assertRaises(ValueError):
                parse_missions([predecessor, changed_route(entry_area=area)])
        scripted = changed_route(events=[{"story": 17}], enter_on_accept=True, return_position=list(source.spawn))
        client_accepted = changed_route(
            events=[{"story": 17}], enter_on_accept=False, return_position=list(source.spawn)
        ) | {"client_accept": {"logic_id": 17, "min_level": 1, "profession": 1}}
        for invalid in (follow_up | {"npc": predecessor["npc"]}, scripted, client_accepted):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "automatic predecessor and delayed"):
                parse_missions([predecessor, invalid])

        with (
            self.assertRaisesRegex(ValueError, "entry_area requires checked ground"),
            self.serve(
                source,
                extra_scenes=(destination,),
                quest=[predecessor, changed_route(entry_area={"position": [0.75, 3.5, 0.25], "radius": 0.125})],
            ),
        ):
            self.fail("Server accepted an entrance area off the source surface")
        solo = Scene(
            3503,
            destination.spawn,
            exit_to=source.class_id,
            ground=source.ground,
            require_ground_contact=True,
            abyssal_start=True,
            copy_deadline=1100,
        )
        with (
            self.assertRaisesRegex(ValueError, "solo challenge cannot use a mission copy entry_area"),
            self.serve(source, extra_scenes=(solo,), quest=[predecessor, changed_route(scene_class=solo.class_id)]),
        ):
            self.fail("Server accepted an entrance area on a solo challenge")
