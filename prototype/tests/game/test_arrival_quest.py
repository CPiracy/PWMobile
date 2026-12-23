"""Exercise arrival-gated quest rewards and private scene assignment."""

import struct
import unittest

import pytest
import test_global_game as fixture
from acceptance_starts import wait_for
from loopback_client import pending_packets, position
from protocol.fixture_fields import integer, scalar_fields

from pwm.db import missions as mission_store
from pwm.game.global_game import LEAVE_COPY_SCENE, Scene
from pwm.game.global_missions import (
    ACCEPTED,
    MISSION_ABANDON,
    MISSION_ABANDON_RESULT,
    TURNED_IN,
    WAIT_ENTER_COPY_SCENE,
    parse_missions,
    validate_arrival_scene,
)
from pwm.game.global_shop import SILVER_COIN, wallet_balance
from pwm.game.navigation import PoleGrid


class ArrivalQuestTest(unittest.TestCase):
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

    def test_arrival_is_private_and_rewards_once_after_acknowledgment(self):
        """Keep two independent arrivals unpaid until their own confirmed scene entry."""
        floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 10.0, 2, 1) + floor * 2)
        source = Scene(11, (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True)
        other = Scene(185, (0.75, 2.5, 0.25), ground=ground, require_ground_contact=True, exit_to=11, arrival_only=True)
        npc = {"data_id": 602, "position": list(source.spawn), "radius": 0.2}
        prior = {"scene_class": 11, "mission_id": 7621, "npc": npc, "action": {"complete_on_accept": True}}
        arrival = {
            "scene_class": 11,
            "mission_id": 7622,
            "npc": npc,
            "action": {"arrival_scene": 185},
            "experience": 7,
            "silver": 11,
        }
        request = integer(1, 7622)
        options = {"extra_scenes": (other,), "quest": [prior, arrival], "starting_stats": fixture.LAB_STARTING_STATS}
        roles = []

        def reply(client, expected):
            """Drain unrelated updates until the required response arrives."""
            for opcode, payload in pending_packets(client, expected):
                if opcode == expected:
                    return dict(scalar_fields(payload))
            self.fail(f"Missing response {expected}")

        with self.serve(source, **options) as (web, game):
            for key, name in ((fixture.TEST_KEY, "ArrivalOne"), (fixture.OTHER_KEY, "ArrivalTwo")):
                with self.connect(game, self.ticket(web, key)[1]) as client:
                    self.take(client, 10003)
                    role = self.create(client, name, profession=1)
                    self.read_scene(client, role)
                    client.send(10276, integer(1, 1))
                    client.send(1)
                    reply(client, 2)
                    client.send(11257, request)
                    self.assertEqual(reply(client, 10482), {2: 0})
                    client.send(11385, request)
                    client.send(1)
                    reply(client, 2)
                    self.assertFalse(game.transfer_role(("local" if key == fixture.TEST_KEY else "second"), role, 185))
                    client.send(11257, integer(1, 7621))
                    reply(client, 10482)
                    client.send(12895, integer(1, 7621))
                    reply(client, 12550)
                    client.send(11257, request)
                    self.assert_mission_entry(reply(client, 10482)[1], 7622, WAIT_ENTER_COPY_SCENE)
                    client.send(12895, request)
                    self.assertEqual(reply(client, 12550), {1: 7622, 2: 0})
                    client.send(11385, request)
                    self.assertEqual(reply(client, 11827), {1: 7622, 2: 0, 3: ACCEPTED})
                    self.assertEqual(self.read_scene(client, role, class_id=185, include_config=False), other.spawn)
                    with web.transaction() as database:
                        self.assertEqual(mission_store.mission_stage(database, role, 7622), ACCEPTED)
                        self.assertEqual(mission_store.mission_arrival(database, role, 7622), 185)
                        self.assertEqual(wallet_balance(database, role, SILVER_COIN, 0), 0)
                    roles.append((key, role))
        with self.serve(source, **options) as (web, game):
            for key, role in roles:
                with self.connect(game, self.ticket(web, key)[1]) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                    self.assertEqual(self.read_scene(client, role, class_id=185), other.spawn)
                    client.send(10276, integer(1, 1))
                    self.assertEqual(reply(client, 12550), {1: 7622, 2: 1})
                    client.send(10276, integer(1, 1))
                    client.send(12895, request)
                    self.assertEqual(reply(client, 12550), {1: 7622, 2: 0})
                    account = "local" if key == fixture.TEST_KEY else "second"
                    recorded = game.role(account, role)
                    self.assertEqual(recorded["scene_instance"], role)
                    self.assertEqual(recorded["experience"], 7)
                    with web.transaction() as database:
                        self.assertEqual(mission_store.mission_stage(database, role, 7622), TURNED_IN)
                        self.assertEqual(wallet_balance(database, role, SILVER_COIN, 0), 11)
                    client.send(11385, request)
                    client.send(1)
                    reply(client, 2)
                    if key == fixture.OTHER_KEY:
                        client.send(LEAVE_COPY_SCENE)
                        assignment = reply(client, 10954)
                        self.assertEqual((assignment[1], assignment[2]), (11, source.instance))
                        client.send(10276, integer(1, 1))
                        client.send(1)
                        reply(client, 2)
                        self.assertFalse(game.transfer_role(account, role, 185))
                        client.send(11385, request)
                        client.send(1)
                        reply(client, 2)
                        with web.transaction() as database:
                            self.assertIsNone(mission_store.mission_arrival(database, role, 7622))
        self.assertNotEqual(roles[0][1], roles[1][1])

        with self.serve(source, **(options | {"quest": [prior]})) as (web, game):
            key, role = roles[0]
            with self.connect(game, self.ticket(web, key)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, role), source.spawn)
                client.send(10276, integer(1, 1))
                client.send(1)
                reply(client, 2)
                self.assertFalse(game.transfer_role("local", role, 185))
                recorded = game.role("local", role)
                self.assertEqual((recorded["scene_class"], recorded["scene_instance"]), (11, source.instance))
                self.assertEqual(recorded["experience"], 7)
                with web.transaction() as database:
                    self.assertIsNone(mission_store.mission_arrival(database, role, 7622))
                    self.assertEqual(mission_store.mission_stage(database, role, 7622), TURNED_IN)
                    self.assertEqual(wallet_balance(database, role, SILVER_COIN, 0), 11)

    def test_removed_arrival_map_restores_only_the_recorded_public_origin(self):
        """Recover a removed private map without overwriting an ordinary missing scene."""
        floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1) + floor * 3)
        primary = Scene(11, (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True)
        origin = Scene(
            38,
            (0.75, 2.5, 0.25),
            ground=ground,
            require_ground_contact=True,
            start_professions=(1,),
            recovery_point=(1.25, 2.5, 0.25),
        )
        private = Scene(
            185,
            (1.25, 2.5, 0.25),
            ground=ground,
            require_ground_contact=True,
            exit_to=11,
            arrival_only=True,
        )
        ordinary = Scene(186, (0.75, 2.5, 0.25), ground=ground, require_ground_contact=True)
        npc = {"data_id": 602, "position": list(origin.spawn), "radius": 0.2}
        prior = {"scene_class": 38, "mission_id": 7621, "npc": npc, "action": {"complete_on_accept": True}}
        arrival = {
            "scene_class": 38,
            "mission_id": 7622,
            "npc": npc,
            "action": {"arrival_scene": 185},
            "experience": 7,
        }

        def drain(client):
            """Read queued entry packets through one heartbeat."""
            client.send(1)
            for opcode, _ in pending_packets(client, 2):
                if opcode == 2:
                    return

        options = {
            "extra_scenes": (origin, private, ordinary),
            "quest": [prior, arrival],
            "starting_stats": fixture.LAB_STARTING_STATS,
        }
        with self.serve(primary, **options) as (web, game):
            role = game.create_role("local", "RemovedArrival", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            self.assertTrue(game.change_mission("local", role, game.missions[7621], commit=False))
            self.assertIsNotNone(game.change_mission("local", role, game.missions[7621], commit=True))
            self.assertTrue(game.change_mission("local", role, game.missions[7622], commit=False))
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, role, class_id=38), origin.spawn)
                client.send(10276, integer(1, 1))
                drain(client)
                client.send(11385, integer(1, 7622))
                self.take(client, 11827)
                self.assertEqual(self.read_scene(client, role, class_id=185, include_config=False), private.spawn)
            self.assertEqual(game.role("local", role)["scene_class"], 185)
            with web.transaction() as database:
                self.assertEqual(mission_store.mission_stage(database, role, 7622), ACCEPTED)
                assert mission_store.arrival_origin(database, role, 185) == (38, 1, *origin.spawn)
            other = game.create_role("second", "RemovedOrdinary", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            with self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, other))
                self.take(client, 12354)
                self.read_scene(client, other, class_id=38)
                client.send(10276, integer(1, 1))
                drain(client)
                self.assertTrue(game.transfer_role("second", other, ordinary.class_id))
                self.read_scene(client, other, class_id=ordinary.class_id, include_config=False)
            old_other = game.role("second", other)
        with self.serve(primary, **(options | {"extra_scenes": (origin,), "quest": [prior]})) as (web, game):
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.assertEqual(self.read_scene(client, role, class_id=38), origin.spawn)
                client.send(10276, integer(1, 1))
                drain(client)
            with web.transaction() as database:
                self.assertEqual(mission_store.mission_stage(database, role, 7622), ACCEPTED)
                self.assertIsNone(mission_store.mission_arrival(database, role, 7622))
            self.assertEqual(game.role("local", role)["experience"], 0)
            with self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, other))
                self.assertEqual(self.take(client, 12354), {1: 1})
            self.assertEqual(game.role("second", other), old_other)

    def test_removed_arrival_uses_checked_source_safe_and_refuses_a_legacy_receipt(self):
        """Keep the saved stage and address if no defensible return remains."""
        from dataclasses import replace

        from sqlalchemy import update

        floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        hole = struct.pack("<IBB", 0, 0, 0)
        header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1)
        ground = PoleGrid(header + floor * 3)
        primary = Scene(11, (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True)
        origin = Scene(
            38,
            (0.75, 2.5, 0.25),
            ground=ground,
            require_ground_contact=True,
            start_professions=(1,),
            recovery_point=(1.25, 2.5, 0.25),
        )
        private = Scene(
            185,
            (1.25, 2.5, 0.25),
            ground=ground,
            require_ground_contact=True,
            exit_to=11,
            arrival_only=True,
        )
        npc = {"data_id": 602, "position": list(origin.spawn), "radius": 0.2}
        prior = {"scene_class": 38, "mission_id": 7621, "npc": npc, "action": {"complete_on_accept": True}}
        arrival = {"scene_class": 38, "mission_id": 7622, "npc": npc, "action": {"arrival_scene": 185}, "experience": 7}
        options = {
            "extra_scenes": (origin, private),
            "quest": [prior, arrival],
            "starting_stats": fixture.LAB_STARTING_STATS,
        }
        roles = []
        with self.serve(primary, **options) as (web, game):
            for account, name in (("local", "SafeReturn"), ("second", "LegacyReturn")):
                role = game.create_role(account, name, {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
                self.assertTrue(game.change_mission(account, role, game.missions[7621], commit=False))
                self.assertIsNotNone(game.change_mission(account, role, game.missions[7621], commit=True))
                self.assertTrue(game.change_mission(account, role, game.missions[7622], commit=False))
                target = replace(private, instance=role)
                game.persist_scene_entry(
                    account,
                    game.role(account, role),
                    target,
                    position=target.spawn,
                    arrival_mission_id=7622,
                )
                roles.append(role)
            with web.transaction(write=True) as database:
                database.execute(
                    update(mission_store.Progress)
                    .where(mission_store.Progress.character_id == roles[1], mission_store.Progress.mission_id == 7622)
                    .values(arrival_origin=None)
                )
            legacy = game.role("second", roles[1])

        changed = replace(origin, spawn=origin.recovery_point, ground=PoleGrid(header + floor + hole + floor))
        with self.serve(primary, **(options | {"extra_scenes": (changed,), "quest": [prior]})) as (web, game):
            self.assertFalse(changed.accepts_entry_position(origin.spawn, changed.ground_profile))
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, roles[0]))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: roles[0]})
                self.assertEqual(self.read_scene(client, roles[0], class_id=38), changed.recovery_point)
            with web.transaction() as database:
                self.assertEqual(mission_store.mission_stage(database, roles[0], 7622), ACCEPTED)
                self.assertIsNone(mission_store.mission_arrival(database, roles[0], 7622))
            with self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, roles[1]))
                self.assertEqual(self.take(client, 12354), {1: 1})
            self.assertEqual(game.role("second", roles[1]), legacy)
            with web.transaction() as database:
                self.assertEqual(mission_store.mission_stage(database, roles[1], 7622), ACCEPTED)
                self.assertEqual(mission_store.mission_arrival(database, roles[1], 7622), 185)


@pytest.mark.parametrize("restore", [False, True])
def test_automatic_private_arrival_waits_for_owner_confirmation(tmp_path, restore):
    """Reward an automatic entry only after the owner's confirmed assignment.

    Args:
        tmp_path: Isolated database reused after reconnecting.
        restore: Whether to restore the saved scene before confirmation.
    """
    floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1) + floor * 3)
    source = Scene(11, (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True)
    other = Scene(185, (0.75, 2.5, 0.25), ground=ground, require_ground_contact=True, exit_to=11, arrival_only=True)
    prior = {
        "scene_class": 11,
        "mission_id": 7621,
        "npc": {"data_id": 602, "position": list(source.spawn), "radius": 0.2},
        "action": {"complete_on_accept": True},
        "auto_accept_next": 7622,
    }
    arrival = {
        "scene_class": 11,
        "mission_id": 7622,
        "npc": None,
        "action": {"arrival_scene": 185, "entry_area": {"position": [1.25, 2.5, 0.25], "radius": 0.2}},
        "experience": 7,
    }
    options = dict(extra_scenes=(other,), quest=[prior, arrival], starting_stats=fixture.LAB_STARTING_STATS)
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "arrival.db"
    with case.serve(source, **options) as (web, game):
        with case.connect(game, case.ticket(web, fixture.OTHER_KEY)[1]) as observer:
            case.take(observer, 10003)
            second = case.create(observer, "Observer", profession=1)
            case.read_scene(observer, second)
            observer.send(10276, integer(1, 1))
            observer.send(13032, position((1.25, 2.5, 0.25)))
            observer.send(11385, integer(1, 7622))
            observer.send(1)
            wait_for(observer, 2)
            assert game.role("second", second)["scene_class"] == 11
            assert not game.transfer_role("second", second, 185)
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            first = case.create(client, "Traveler", profession=1)
            case.read_scene(client, first)
            client.send(10276, integer(1, 1))
            client.send(1)
            wait_for(client, 2)
            client.send(11385, integer(1, 7622))
            client.send(1)
            wait_for(client, 2)
            assert game.role("local", first)["scene_class"] == 11

            client.send(11257, integer(1, 7621))
            assert wait_for(client, 10482)[2] == 1
            client.send(12895, integer(1, 7621))
            assert wait_for(client, 12550) == {1: 7621, 2: 1}
            client.send(MISSION_ABANDON, integer(1, 7622))
            assert wait_for(client, MISSION_ABANDON_RESULT) == {1: 7622, 2: 0}
            client.send(11385, integer(1, 7622))
            client.send(1)
            wait_for(client, 2)
            with web.transaction() as database:
                assert mission_store.mission_stage(database, first, 7622) == ACCEPTED
                assert mission_store.mission_arrival(database, first, 7622) is None
            client.send(13032, position((1.25, 2.5, 0.25)))
            client.send(11385, integer(1, 7622))
            assert wait_for(client, 11827) == {1: 7622, 2: 0, 3: ACCEPTED}
            assert case.read_scene(client, first, class_id=185, include_config=False) == other.spawn
            client.send(LEAVE_COPY_SCENE)
            client.send(1)
            wait_for(client, 2)
            with web.transaction() as database:
                assert mission_store.mission_stage(database, first, 7622) == ACCEPTED
                assert mission_store.mission_arrival(database, first, 7622) == 185
                assert mission_store.mission_stage(database, second, 7622) is None
            assert game.role("local", first)["experience"] == 0
            assert game.role("local", first)["scene_instance"] == first
            if not restore:
                client.send(10276, integer(1, 1))
                assert wait_for(client, 12550) == {1: 7622, 2: 1}

    with case.serve(source, **options) as (web, game):
        with case.connect(game, case.ticket(web, fixture.OTHER_KEY)[1]) as observer:
            case.take(observer, 10003)
            observer.send(11271, integer(1, first))
            assert wait_for(observer, 12354) == {1: 1}
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, first))
            case.take(client, 12354)
            assert case.read_scene(client, first, class_id=185) == other.spawn
            client.send(10276, integer(1, 1))
            if restore:
                assert wait_for(client, 12550) == {1: 7622, 2: 1}
            client.send(10276, integer(1, 1))
            client.send(12895, integer(1, 7622))
            assert wait_for(client, 12550) == {1: 7622, 2: 0}
            client.send(LEAVE_COPY_SCENE)
            case.read_scene(client, first, class_id=11, include_config=False)
            client.send(10276, integer(1, 1))
            client.send(13032, position((1.25, 2.5, 0.25)))
            client.send(11385, integer(1, 7622))
            client.send(1)
            wait_for(client, 2)
            assert game.role("local", first)["scene_class"] == 11
            assert game.role("local", first)["experience"] == 7
            assert game.role("second", second)["experience"] == 0
            with web.transaction() as database:
                assert mission_store.mission_stage(database, first, 7622) == TURNED_IN
                assert mission_store.mission_stage(database, second, 7622) is None
                assert mission_store.mission_arrival(database, first, 7622) is None


@pytest.mark.parametrize("problem", ["no_automatic_parent", "abandonable", "npc", "off_ground"])
def test_automatic_arrival_requires_an_explicit_grounded_predecessor_route(problem):
    """Reject ambiguous entry routes and assignments that could be stranded.

    Args:
        problem: Invalid variation of an otherwise checked automatic route.
    """
    floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 10.0, 2, 1) + floor * 2)
    source = Scene(11, (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True)
    target = Scene(185, (0.75, 2.5, 0.25), ground=ground, require_ground_contact=True, exit_to=11, arrival_only=True)
    prior = {
        "scene_class": 11,
        "mission_id": 7621,
        "npc": {"data_id": 602, "position": list(source.spawn), "radius": 0.2},
        "action": {"complete_on_accept": True},
        "auto_accept_next": 7622,
    }
    arrival = {
        "scene_class": 11,
        "mission_id": 7622,
        "npc": None,
        "action": {"arrival_scene": 185, "entry_area": {"position": [0.75, 2.5, 0.25], "radius": 0.2}},
    }
    if problem == "off_ground":
        arrival["action"]["entry_area"]["position"][1] = 100
        parsed = parse_missions([prior, arrival])[7622]
        with pytest.raises(ValueError):
            validate_arrival_scene(parsed, {11: source, 185: target})
        return
    if problem == "no_automatic_parent":
        del prior["auto_accept_next"]
    elif problem == "abandonable":
        arrival["can_abandon"] = True
    else:
        arrival["npc"] = prior["npc"]
    with pytest.raises(ValueError):
        parse_missions([prior, arrival])
