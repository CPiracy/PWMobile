import struct
import unittest
from dataclasses import replace

import pytest
import test_global_game as fixture
from listeners import running_listeners
from loopback_client import pending_packets, position
from protocol.fixture_fields import integer, scalar_fields

from pwm.api.local_world import LocalWorldServer
from pwm.db import missions as mission_store
from pwm.game.global_game import LEAVE_COPY_SCENE, GlobalGameServer, Scene, SceneNpc
from pwm.game.global_missions import (
    ACCEPTED,
    COMPLETED,
    MISSION_ABANDON,
    MISSION_ABANDON_RESULT,
    TURNED_IN,
    WAIT_ENTER_COPY_SCENE,
    parse_mission,
    parse_missions,
    validate_arrival_scene,
)
from pwm.game.global_shop import MAX_BALANCE, SILVER_COIN, save_wallet_balance, wallet_balance
from pwm.game.navigation import PoleGrid

SOURCE = 11
PRIVATE = 185
PRIOR = 7621
ARRIVAL = 7622
REPORT = 7623
FRONT = 7624
SPAWN = [0.25, 2.5, 0.25]
ENTRY = [0.75, 2.5, 0.25]
REPORT_POINT = [1.75, 2.5, 0.25]
FRONT_POINT = [2.25, 2.5, 0.25]
NPC = {"data_id": 602, "position": SPAWN, "radius": 0.2}


@pytest.fixture
def arrival_scenes():
    """Create a grounded private entrance with a separate public handover."""
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 3.0, 0.5, 0.0, 6, 1) + cell * 6)
    source = Scene(
        SOURCE,
        tuple(SPAWN),
        ground=ground,
        require_ground_contact=True,
        npcs=(SceneNpc(6002, 602, tuple(SPAWN), 1, 1),),
    )
    private = Scene(
        PRIVATE,
        tuple(ENTRY),
        ground=ground,
        require_ground_contact=True,
        exit_to=SOURCE,
        arrival_only=True,
        exit_position=tuple(SPAWN),
    )
    return source, private


@pytest.mark.parametrize(
    ("area", "on_return"),
    [
        ({"position": REPORT_POINT, "radius": 0.3}, False),
        ({"position": REPORT_POINT}, True),
        ({"position": REPORT_POINT, "radius": 0}, True),
        ({"position": ENTRY, "radius": 0.2}, True),
        ({"position": [100, 2.5, 0.25], "radius": 0.2}, True),
    ],
)
def test_invalid_escape_area_is_rejected_at_load(area, on_return, arrival_scenes):
    """Reject invalid, ungrounded and already satisfied escape requirements."""
    source, private = arrival_scenes
    row = {
        "scene_class": SOURCE,
        "mission_id": ARRIVAL,
        "npc": NPC,
        "action": {"arrival_scene": PRIVATE, "return_area": area},
        "turn_in_on_return": on_return,
    }
    if on_return:
        row["turn_in_npc"] = NPC
    with pytest.raises(ValueError):
        quest = parse_mission(row, PRIOR)
        validate_arrival_scene(quest, {SOURCE: source, PRIVATE: private})


def test_escape_area_is_not_a_public_walk_objective(arrival_scenes):
    """Keep the private departure check separate from public movement."""
    source, private = arrival_scenes
    quest = parse_mission(
        {
            "scene_class": SOURCE,
            "mission_id": ARRIVAL,
            "npc": NPC,
            "action": {"arrival_scene": PRIVATE, "return_area": {"position": REPORT_POINT, "radius": 0.2}},
            "turn_in_on_return": True,
            "turn_in_npc": NPC,
        },
        PRIOR,
    )
    validate_arrival_scene(quest, {SOURCE: source, PRIVATE: private})
    assert quest.action is None
    assert quest.arrival_return_area.position == tuple(REPORT_POINT)


@pytest.mark.parametrize("point", [REPORT_POINT, ENTRY, [100, 2.5, 0.25]])
def test_first_private_walk_requires_a_reachable_point_after_entry(point, arrival_scenes):
    """Admit at a public contact, but turn in only after walking inside the owned room."""
    source, private = arrival_scenes
    row = {
        "scene_class": SOURCE,
        "mission_id": ARRIVAL,
        "npc": NPC,
        "action": {"arrival_scene": PRIVATE, "walk_area": {"position": point, "radius": 0.2}},
        "turn_in_on_move": True,
    }
    scenes = {SOURCE: source, PRIVATE: private}
    if point != REPORT_POINT:
        with pytest.raises(ValueError):
            validate_arrival_scene(parse_mission(row, PRIOR), scenes)
        return
    quest = parse_mission(row, PRIOR)
    validate_arrival_scene(quest, scenes)
    assert quest.arrival_scene == PRIVATE
    assert not quest.arrival_continuation
    assert quest.action.position == tuple(REPORT_POINT)


@pytest.mark.parametrize(("return_turn_in", "escape"), [(False, False), (True, False), (True, True)])
def test_arrival_reward_respects_the_configured_return(tmp_path, return_turn_in, escape, arrival_scenes):
    """Wait for a native leave and acknowledged public return when requested."""
    source, private = arrival_scenes
    quests = [
        {"scene_class": SOURCE, "mission_id": PRIOR, "npc": NPC, "action": {"complete_on_accept": True}},
        {
            "scene_class": SOURCE,
            "mission_id": ARRIVAL,
            "npc": NPC,
            "action": {"arrival_scene": PRIVATE},
            "silver": 11,
            "experience": 7,
            **({"turn_in_on_return": True, "turn_in_npc": NPC} if return_turn_in else {}),
        },
    ]
    if escape:
        quests[1]["action"]["return_area"] = {"position": REPORT_POINT, "radius": 0.2}
    case = ArrivalWalkTest()
    with (
        LocalWorldServer(
            tmp_path / "arrival-return.db", port=0, accounts={"local": fixture.TEST_KEY, "second": fixture.OTHER_KEY}
        ) as web,
        GlobalGameServer(
            web,
            0,
            source,
            extra_scenes=(private,),
            quest=quests,
            send_mask=fixture.SERVER_MASK,
            starting_stats=fixture.LAB_STARTING_STATS,
        ) as game,
    ):
        web.game = game
        with running_listeners(web, game):
            with case.connect(game, case.ticket(web, fixture.OTHER_KEY)[1]) as witness:
                case.take(witness, 10003)
                other = case.create(witness, "ReturnWitness", profession=1)
                case.assignment(witness, other, SOURCE)
            with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
                case.take(client, 10003)
                role = case.create(client, "ReturnCourier", profession=1)
                assert role != private.instance
                case.assignment(client, role, SOURCE)
                case.arrive(client)
                assert case.reply(client, 10954)[1] == PRIVATE
                case.reply(client, 12507)
                client.send(LEAVE_COPY_SCENE)
                case.barrier(client)
                assert game.role("local", role)["scene_class"] == PRIVATE
                assert case.state(game, role) == ([ACCEPTED, None, None], 0)
                client.send(10276, integer(1, 1))
                case.barrier(client)
                if not return_turn_in:
                    assert case.state(game, role) == ([TURNED_IN, None, None], 11)
                    assert game.role("local", role)["experience"] == 7
                    return
                if escape:
                    client.send(LEAVE_COPY_SCENE)
                    case.assignment(client, role, SOURCE)
                    client.send(12895, integer(1, ARRIVAL))
                    case.barrier(client)
                    assert case.state(game, role) == ([ACCEPTED, None, None], 0)
                    client.send(11385, integer(1, ARRIVAL))
                    case.assignment(client, role, PRIVATE)
                    client.send(13032, position(REPORT_POINT))
                    case.barrier(client)
                assert case.state(game, role) == ([ACCEPTED, None, None], 0)
                client.send(LEAVE_COPY_SCENE)
                assert case.reply(client, 10954)[1] == SOURCE
                case.reply(client, 12507)
                assert case.state(game, role) == ([COMPLETED, None, None], 0)
                assert game.role("local", role)["experience"] == 0
            with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
                case.take(client, 10003)
                client.send(11271, integer(1, role))
                case.reply(client, 12354)
                case.assignment(client, role, SOURCE)
                assert case.state(game, role) == ([TURNED_IN, None, None], 11)
                assert game.role("local", role)["experience"] == 7
                client.send(10276, integer(1, 1))
                client.send(12895, integer(1, ARRIVAL))
                case.barrier(client)
                assert case.state(game, role) == ([TURNED_IN, None, None], 11)
                assert game.role("local", role)["experience"] == 7
                assert case.state(game, other) == ([None, None, None], 0)


class ArrivalWalkTest(unittest.TestCase):
    """Run ordered private journey stages through the native TCP listener."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    assert_mission_entry = fixture.GlobalGameTest.assert_mission_entry

    def reply(self, client, expected):
        """Read a required application packet while draining unrelated updates.

        Args:
            client: Authenticated loopback connection.
            expected: Native command to wait for.

        Returns:
            Scalar fields of the required packet.
        """
        for opcode, payload in pending_packets(client, expected):
            if opcode == expected:
                return dict(scalar_fields(payload))
        self.fail(f"Missing response {expected}")

    def barrier(self, client):
        """Finish all preceding requests with a heartbeat response.

        Args:
            client: Connected TCP client.
        """
        client.send(1)
        self.reply(client, 2)

    def state(self, game, role):
        """Read the exact persisted quest stages and silver reward.

        Args:
            game: Open isolated game server.
            role: Stored character ID.

        Returns:
            Three journey stages and the character's balance.
        """
        with game.world.transaction() as database:
            return (
                [mission_store.mission_stage(database, role, key) for key in (ARRIVAL, REPORT, FRONT)],
                wallet_balance(database, role, SILVER_COIN, 0),
            )

    def arrive(self, client):
        """Complete the source talk and enter the role's own private journey.

        Args:
            client: Selected and acknowledged role.
        """
        client.send(11257, integer(1, PRIOR))
        self.reply(client, 10482)
        client.send(12895, integer(1, PRIOR))
        self.assertEqual(self.reply(client, 12550), {1: PRIOR, 2: 1})
        client.send(11257, integer(1, ARRIVAL))
        self.assert_mission_entry(self.reply(client, 10482)[1], ARRIVAL, WAIT_ENTER_COPY_SCENE)
        client.send(11385, integer(1, ARRIVAL))

    def assignment(self, client, role, scene, *, before_ack=None):
        """Require the requested private or public scene and acknowledge it.

        Args:
            client: Connected role receiving its assignment.
            role: Expected role identity.
            scene: Expected scene and private instance if applicable.
            before_ack: Optional assertion before the scene is acknowledged.
        """
        packet = self.reply(client, 10954)
        self.assertEqual((packet[1], packet[2], packet[5]), (scene, role if scene == PRIVATE else 1, role))
        self.reply(client, 12507)
        if before_ack is not None:
            before_ack()
        client.send(10276, integer(1, 1))
        self.barrier(client)

    def test_arrival_walks_wait_for_their_order_and_resume_only_the_owners_active_stage(self):
        """Pay each checked movement once despite leaving, restarting and invalid entry requests."""
        floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 3.0, 0.5, 0.0, 6, 1) + floor * 6)
        source = Scene(SOURCE, tuple(SPAWN), ground=ground, require_ground_contact=True)
        private = Scene(
            PRIVATE,
            tuple(ENTRY),
            ground=ground,
            require_ground_contact=True,
            exit_to=SOURCE,
            arrival_only=True,
            npcs=(SceneNpc(6003, 603, tuple(REPORT_POINT), 1, 0),),
        )
        quests = [
            {"scene_class": SOURCE, "mission_id": PRIOR, "npc": NPC, "action": {"complete_on_accept": True}},
            {
                "scene_class": SOURCE,
                "mission_id": ARRIVAL,
                "npc": NPC,
                "action": {"arrival_scene": PRIVATE},
                "silver": 11,
                "auto_accept_next": REPORT,
            },
            {
                "scene_class": PRIVATE,
                "mission_id": REPORT,
                "npc": None,
                "action": {"position": REPORT_POINT, "radius": 0.2},
                "turn_in_on_move": True,
                "turn_in_npc": {"data_id": 603, "position": REPORT_POINT, "radius": 0.5},
                "silver": 7,
                "auto_accept_next": FRONT,
            },
            {
                "scene_class": PRIVATE,
                "mission_id": FRONT,
                "npc": None,
                "action": {"position": FRONT_POINT, "radius": 0.2},
                "turn_in_on_move": True,
                "silver": 13,
            },
        ]
        options = {"extra_scenes": (private,), "quest": quests, "starting_stats": fixture.LAB_STARTING_STATS}
        roles = []
        with self.serve(source, **options) as (web, game):
            for key, name in ((fixture.TEST_KEY, "TravelReporter"), (fixture.OTHER_KEY, "TravelWitness")):
                with self.connect(game, self.ticket(web, key)[1]) as client:
                    self.take(client, 10003)
                    if roles:
                        client.send(11271, integer(1, roles[0]))
                        self.assertEqual(self.reply(client, 12354), {1: 1})
                    role = self.create(client, name, profession=1)
                    self.assignment(client, role, SOURCE)
                    self.arrive(client)

                    def check_unacknowledged():
                        """Keep all subsequent stages absent before confirming the arrival."""
                        client.send(13032, position(REPORT_POINT))
                        self.barrier(client)
                        self.assertEqual(self.state(game, role), ([ACCEPTED, None, None], 0))

                    self.assignment(client, role, PRIVATE, before_ack=check_unacknowledged)
                    self.assertEqual(self.state(game, role), ([TURNED_IN, ACCEPTED, None], 11))
                    saved = game.role("local" if key == fixture.TEST_KEY else "second", role)
                    client.send(13032, position(tuple(saved[axis] for axis in "xyz")))
                    self.barrier(client)
                    self.assertEqual(self.state(game, role), ([TURNED_IN, ACCEPTED, None], 11))
                    roles.append(role)
            first, second = roles
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, first))
                self.reply(client, 12354)
                self.assignment(client, first, PRIVATE)
                client.send(11257, integer(1, FRONT))
                self.assertEqual(self.reply(client, 10482), {2: 0})
                client.send(12895, integer(1, REPORT))
                self.assertEqual(self.reply(client, 12550), {1: REPORT, 2: 0})
                client.send(13032, position(FRONT_POINT))
                self.barrier(client)
                self.assertEqual(self.state(game, first), ([TURNED_IN, ACCEPTED, None], 11))
                self.assertEqual(self.state(game, second), ([TURNED_IN, ACCEPTED, None], 11))
                self.assertFalse(game.transfer_role("second", second, PRIVATE))
                self.assertIsNone(
                    game.save_position(
                        "local",
                        first,
                        REPORT_POINT,
                        scene=replace(game.scenes[PRIVATE], instance=second),
                        mission_progress=True,
                        move_from=FRONT_POINT,
                        ground_profile=private.ground_profile,
                    )
                )
                client.send(LEAVE_COPY_SCENE)
                self.assignment(client, first, SOURCE)
                self.assertFalse(game.transfer_role("local", first, PRIVATE))
                self.assertFalse(game.transfer_role("second", first, PRIVATE))
                client.send(11385, integer(1, FRONT))
                self.barrier(client)
                self.assertEqual(game.role("local", first)["scene_class"], SOURCE)
                client.send(11385, integer(1, REPORT))
                self.assignment(client, first, PRIVATE)
                self.assertEqual(self.state(game, first), ([TURNED_IN, ACCEPTED, None], 11))
                with web.transaction(write=True) as database:
                    save_wallet_balance(database, first, SILVER_COIN, MAX_BALANCE)
                client.send(13032, position(REPORT_POINT))
                self.barrier(client)
                self.assertEqual(self.state(game, first), ([TURNED_IN, ACCEPTED, None], MAX_BALANCE))
                persisted = game.role("local", first)
                self.assertEqual(tuple(persisted[axis] for axis in "xyz"), tuple(ENTRY))
                with web.transaction(write=True) as database:
                    save_wallet_balance(database, first, SILVER_COIN, 11)
                client.send(13032, position(REPORT_POINT))
                self.barrier(client)
                self.assertEqual(self.state(game, first), ([TURNED_IN, TURNED_IN, ACCEPTED], 18))
                client.send(LEAVE_COPY_SCENE)
                self.assignment(client, first, SOURCE)
        with self.serve(source, **options) as (web, game):
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, first))
                self.reply(client, 12354)
                self.assignment(client, first, SOURCE)
                client.send(11385, integer(1, ARRIVAL))
                client.send(11385, integer(1, REPORT))
                self.barrier(client)
                self.assertEqual(game.role("local", first)["scene_class"], SOURCE)
                client.send(11385, integer(1, FRONT))
                self.assignment(client, first, PRIVATE)
                self.assertEqual(self.state(game, first), ([TURNED_IN, TURNED_IN, ACCEPTED], 18))
                client.send(13032, position(FRONT_POINT))
                self.barrier(client)
                self.assertEqual(self.state(game, first), ([TURNED_IN, TURNED_IN, TURNED_IN], 31))
                client.send(13032, position(FRONT_POINT))
                client.send(12895, integer(1, FRONT))
                self.barrier(client)
                self.assertEqual(self.state(game, first), ([TURNED_IN, TURNED_IN, TURNED_IN], 31))
                client.send(LEAVE_COPY_SCENE)
                self.assignment(client, first, SOURCE)
                client.send(11385, integer(1, FRONT))
                self.barrier(client)
                self.assertEqual(game.role("local", first)["scene_class"], SOURCE)
                self.assertEqual(self.state(game, second), ([TURNED_IN, ACCEPTED, None], 11))

    def test_manual_private_walk_acceptance_and_reentry(self):
        """Require explicit owner acceptance after arrival and allow lawful private reentry."""
        floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 3.0, 0.5, 0.0, 6, 1) + floor * 6)
        source = Scene(SOURCE, tuple(SPAWN), ground=ground, require_ground_contact=True)
        private = Scene(
            PRIVATE, tuple(ENTRY), ground=ground, require_ground_contact=True, exit_to=SOURCE, arrival_only=True
        )
        quests = [
            {"scene_class": SOURCE, "mission_id": PRIOR, "npc": NPC, "action": {"complete_on_accept": True}},
            {
                "scene_class": SOURCE,
                "mission_id": ARRIVAL,
                "npc": NPC,
                "action": {"arrival_scene": PRIVATE},
                "silver": 11,
            },
            {
                "scene_class": PRIVATE,
                "mission_id": REPORT,
                "npc": None,
                "prerequisite_id": ARRIVAL,
                "action": {"position": REPORT_POINT, "radius": 0.2},
                "turn_in_on_move": True,
                "accept_in_arrival": True,
                "can_abandon": True,
                "silver": 7,
            },
            {
                "scene_class": PRIVATE,
                "mission_id": FRONT,
                "npc": None,
                "prerequisite_id": REPORT,
                "action": {"position": FRONT_POINT, "radius": 0.2},
                "turn_in_on_move": True,
                "accept_in_arrival": True,
                "silver": 13,
            },
        ]
        options = {"extra_scenes": (private,), "quest": quests, "starting_stats": fixture.LAB_STARTING_STATS}
        with self.serve(source, **options) as (web, game):
            with self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as witness:
                self.take(witness, 10003)
                other = self.create(witness, "ManualWitness", profession=1)
                self.assignment(witness, other, SOURCE)
                self.arrive(witness)
                self.assignment(witness, other, PRIVATE)
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "ManualArrival", profession=1)
                self.assertNotEqual(role, private.instance)
                self.assignment(client, role, SOURCE)
                self.arrive(client)
                self.assignment(client, role, PRIVATE)
                self.assertEqual(self.state(game, role), ([TURNED_IN, None, None], 11))
                client.send(13032, position(REPORT_POINT))
                self.barrier(client)
                self.assertEqual(self.state(game, role), ([TURNED_IN, None, None], 11))
                client.send(LEAVE_COPY_SCENE)
                self.assignment(client, role, SOURCE)
                client.send(11257, integer(1, REPORT))
                self.assertEqual(self.reply(client, 10482), {2: 0})
                client.send(11385, integer(1, FRONT))
                self.barrier(client)
                self.assertEqual(game.role("local", role)["scene_class"], SOURCE)
                client.send(11385, integer(1, REPORT))
                self.assignment(client, role, PRIVATE)
                self.assertEqual(self.state(game, role), ([TURNED_IN, None, None], 11))
                self.assertIsNone(game.change_mission("local", role, game.missions[REPORT], commit=False))
                self.assertIsNone(
                    game.change_mission(
                        "local",
                        role,
                        game.missions[REPORT],
                        commit=False,
                        contact_scene=replace(private, instance=role + 1),
                    )
                )
                self.assertIsNone(
                    game.change_mission(
                        "second",
                        role,
                        game.missions[REPORT],
                        commit=False,
                        contact_scene=replace(private, instance=role),
                    )
                )
                client.send(11257, integer(1, FRONT))
                self.assertEqual(self.reply(client, 10482), {2: 0})
                client.send(11257, integer(1, REPORT))
                self.assert_mission_entry(self.reply(client, 10482)[1], REPORT, ACCEPTED)
                client.send(11257, integer(1, REPORT))
                self.assertEqual(self.reply(client, 10482), {2: 0})
                client.send(12895, integer(1, REPORT))
                self.assertEqual(self.reply(client, 12550), {1: REPORT, 2: 0})
                self.assertEqual(self.state(game, role), ([TURNED_IN, ACCEPTED, None], 11))
                client.send(LEAVE_COPY_SCENE)
                self.assignment(client, role, SOURCE)
                client.send(11385, integer(1, REPORT))
                self.assignment(client, role, PRIVATE)
                client.send(MISSION_ABANDON, integer(1, REPORT))
                self.assertEqual(self.reply(client, MISSION_ABANDON_RESULT), {1: REPORT, 2: 1})
                self.assertEqual(self.state(game, role), ([TURNED_IN, None, None], 11))
                client.send(11257, integer(1, REPORT))
                self.assert_mission_entry(self.reply(client, 10482)[1], REPORT, ACCEPTED)
                client.send(13032, position(REPORT_POINT))
                self.barrier(client)
                self.assertEqual(self.state(game, role), ([TURNED_IN, TURNED_IN, None], 18))
                client.send(LEAVE_COPY_SCENE)
                self.assignment(client, role, SOURCE)
                client.send(11385, integer(1, REPORT))
                self.barrier(client)
                self.assertEqual(game.role("local", role)["scene_class"], SOURCE)
                client.send(11385, integer(1, FRONT))
                self.assignment(client, role, PRIVATE)
                client.send(11257, integer(1, FRONT))
                self.assert_mission_entry(self.reply(client, 10482)[1], FRONT, ACCEPTED)
                client.send(13032, position(FRONT_POINT))
                self.barrier(client)
                self.assertEqual(self.state(game, role), ([TURNED_IN, TURNED_IN, TURNED_IN], 31))
                self.assertEqual(self.state(game, other), ([TURNED_IN, None, None], 11))
                client.send(12895, integer(1, FRONT))
                self.assertEqual(self.reply(client, 12550), {1: FRONT, 2: 0})

    def test_manual_private_walk_rejects_incompatible_profile(self):
        """Reject mixed admission modes and incompatible predecessors."""
        prior = {"scene_class": SOURCE, "mission_id": PRIOR, "npc": NPC, "action": {"complete_on_accept": True}}
        arrival = {"scene_class": SOURCE, "mission_id": ARRIVAL, "npc": NPC, "action": {"arrival_scene": PRIVATE}}
        walk = {
            "scene_class": PRIVATE,
            "mission_id": REPORT,
            "npc": None,
            "prerequisite_id": ARRIVAL,
            "action": {"position": REPORT_POINT, "radius": 0.2},
            "turn_in_on_move": True,
            "accept_in_arrival": True,
        }
        for update in (
            {"accept_in_arrival": 1},
            {"turn_in_on_move": False},
            {"npc": NPC},
            {"turn_in_npc": NPC},
            {"prerequisite_any_of": [PRIOR, ARRIVAL]},
            {"prerequisite_id": PRIOR},
            {"client_accept": {}},
            {"pickup_prerequisite": {}},
            {"choice_prerequisite": ARRIVAL},
        ):
            with self.subTest(update=update), self.assertRaises(ValueError):
                parse_missions([prior, arrival, walk | update])
        with self.assertRaises(ValueError):
            parse_missions([prior, arrival | {"auto_accept_next": REPORT}, walk])
