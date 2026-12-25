"""Exercise a profession delivery from a private journey over loopback TCP."""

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

from pwm.config.quests import Quest
from pwm.db import missions as mission_store
from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_missions import ACCEPTED, COMPLETED, TURNED_IN, parse_missions, validate_transfer_scene
from pwm.game.navigation import PoleGrid

SOURCE, PRIVATE, CITY = 11, 185, 12
PRIOR, ARRIVAL, REPORT, FIRST_BRANCH, SECOND_BRANCH = 7621, 7622, 7623, 7624, 7625
SPAWN, ENTRY, REPORT_POINT, CITY_SPAWN, RECIPIENT = (
    (0.25, 2.5, 0.25),
    (0.75, 2.5, 0.25),
    (1.75, 2.5, 0.25),
    (0.25, 2.5, 0.25),
    (2.25, 2.5, 0.25),
)
GIVER = {"data_id": 603, "position": list(REPORT_POINT), "radius": 0.2}
DELIVERY = {"data_id": 604, "position": list(RECIPIENT), "radius": 0.2}


def profile():
    """Describe a manual branch after an automatically offered arrival report."""
    npc = {"data_id": 602, "position": list(SPAWN), "radius": 0.2}
    return [
        {"scene_class": SOURCE, "mission_id": PRIOR, "npc": npc, "action": {"complete_on_accept": True}},
        {
            "scene_class": SOURCE,
            "mission_id": ARRIVAL,
            "npc": npc,
            "action": {"arrival_scene": PRIVATE},
            "auto_accept_next": REPORT,
        },
        {
            "scene_class": PRIVATE,
            "mission_id": REPORT,
            "npc": None,
            "action": {"position": list(REPORT_POINT), "radius": 0.2},
            "arrival_report": True,
            "turn_in_npc": GIVER,
        },
        *[
            {
                "scene_class": CITY,
                "mission_id": branch,
                "npc": {**GIVER, "scene_class": PRIVATE},
                "turn_in_npc": DELIVERY,
                "prerequisite_any_of": [REPORT],
                "transfer_profession": profession,
                "action": {"speak": True},
                "silver": 11,
            }
            for branch, profession in ((FIRST_BRANCH, 0), (SECOND_BRANCH, 1))
        ],
    ]


def test_transfer_and_admission_must_allow_the_same_profession():
    """Reject a contradictory transfer before the character reaches the private giver."""
    rows = profile()
    rows[-1]["access"] = {"professions": [0], "any_of": [REPORT]}
    with pytest.raises(ValueError, match="every prerequisite"):
        parse_missions(rows)
    rows[-1]["access"]["professions"] = [1]
    assert parse_missions(rows)[SECOND_BRANCH].transfer_profession == 1


def scenes():
    """Return checked terrain for the private journey and both ordinary maps."""
    floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 3.0, 0.5, 0.0, 6, 1) + floor * 6)
    return (
        Scene(SOURCE, SPAWN, ground=ground, require_ground_contact=True),
        Scene(
            PRIVATE,
            ENTRY,
            ground=ground,
            require_ground_contact=True,
            exit_to=SOURCE,
            arrival_only=True,
            npcs=(SceneNpc(6003, 603, REPORT_POINT, 1, 0),),
        ),
        Scene(
            CITY,
            CITY_SPAWN,
            ground=ground,
            require_ground_contact=True,
            npcs=(SceneNpc(6004, 604, RECIPIENT, 1, 0), SceneNpc(6005, 605, RECIPIENT, 1, 0)),
        ),
    )


@pytest.mark.parametrize(
    "problem", ["bool", "negative", "no_report", "auto", "local", "not_speech", "duplicate", "profession_route"]
)
def test_profile_requires_manual_profession_delivery(problem):
    """Reject an invalid branch even when its ordinary mission route is valid."""
    quests = deepcopy(profile())
    branch = quests[-2]
    if problem == "bool":
        branch["transfer_profession"] = True
    elif problem == "negative":
        branch["transfer_profession"] = -1
    elif problem == "no_report":
        branch["prerequisite_any_of"] = [PRIOR]
    elif problem == "auto":
        quests[2]["auto_accept_next"] = FIRST_BRANCH
    elif problem == "local":
        branch["npc"].pop("scene_class")
    elif problem == "not_speech":
        branch["action"] = {"complete_on_accept": True}
    elif problem == "duplicate":
        quests[-1]["transfer_profession"] = branch["transfer_profession"]
    elif problem == "profession_route":
        quests[0]["turn_in_npc"] = quests[0]["npc"]
        quests[0]["npc"] = None
        quests[0]["start_professions"] = [1]
    with pytest.raises(ValueError):
        parse_missions(quests)


@pytest.mark.parametrize("problem", ["public_source", "private_destination", "missing_giver", "missing_recipient"])
def test_profile_requires_registered_contacts(problem):
    """Reject an invalid scene or a missing mission actor before opening the listener.

    Args:
        problem: Scene or contact configuration that would prevent a valid transfer.
    """
    source, private, city = scenes()
    mission = parse_missions(profile())[FIRST_BRANCH]
    if problem == "public_source":
        private = replace(private, arrival_only=False, exit_to=None)
    elif problem == "private_destination":
        city = replace(city, arrival_only=True, exit_to=SOURCE)
    elif problem == "missing_giver":
        private = replace(private, npcs=())
    elif problem == "missing_recipient":
        city = replace(city, npcs=())
    with pytest.raises(ValueError):
        validate_transfer_scene(mission, {scene.class_id: scene for scene in (source, private, city)})


def public_delivery():
    """Offer a non-career delivery from the last public contact."""
    prior = profile()[0]
    return [
        prior,
        {
            "mission_id": FIRST_BRANCH,
            "prerequisite_id": PRIOR,
            "scene_class": CITY,
            "npc": prior["npc"] | {"scene_class": SOURCE},
            "turn_in_npc": DELIVERY,
            "public_transfer": True,
            "can_abandon": True,
            "action": {"speak": True},
            "silver": 11,
        },
    ]


def test_inline_public_delivery_keeps_the_transfer():
    """Pass the existing public handoff through the inline quest model."""
    typed = [Quest.model_validate(row).model_dump(exclude_none=True) for row in public_delivery()]
    delivery = parse_missions(typed)[FIRST_BRANCH]
    assert delivery.public_transfer and delivery.npc.scene_class == SOURCE and delivery.scene_class == CITY


@pytest.mark.parametrize("problem", ("not_boolean", "local", "automatic", "private", "unrelated", "profession"))
def test_public_delivery_is_not_a_generic_teleport(problem):
    """Reject an invalid transition before loading any characters.

    Args:
        problem: Condition violating a manual public-to-public delivery.
    """
    prior, delivery = public_delivery()
    if problem == "not_boolean":
        delivery["public_transfer"] = 1
    elif problem == "local":
        delivery["npc"]["scene_class"] = CITY
    elif problem == "automatic":
        prior["auto_accept_next"] = FIRST_BRANCH
    elif problem == "unrelated":
        delivery["npc"]["data_id"] = 606
    elif problem == "profession":
        delivery["transfer_profession"] = 0
    else:
        source, private, city = scenes()
        quest = parse_missions([prior, delivery])[FIRST_BRANCH]
        source = replace(source, arrival_only=True, exit_to=CITY)
        with pytest.raises(ValueError):
            validate_transfer_scene(quest, {SOURCE: source, PRIVATE: private, CITY: city})
        return
    with pytest.raises(ValueError):
        parse_missions([prior, delivery])


class MissionTransferTest(unittest.TestCase):
    """Check that acceptance and delivery require the correct role, map and contact."""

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
    arrive = walk_fixture.ArrivalWalkTest.arrive

    def stage(self, game, role, mission):
        """Read the recorded stage independently of the client response."""
        with game.world.transaction() as database:
            return mission_store.mission_stage(database, role, mission)

    def test_transfer_is_atomic_and_requires_destination_dialogue(self):
        """Reject early, off-map, foreign-profession and failed transfers, then restore and hand in."""
        source, private, city = scenes()
        stats = fixture.LAB_STARTING_STATS | {"0:0": fixture.LAB_STARTING_STATS["1:0"]}
        options = {"extra_scenes": (private, city), "quest": profile(), "starting_stats": stats}

        def speech(actor):
            """Encode a contact request for the first profession's delivery."""
            return integer(1, FIRST_BRANCH) + integer(3, 3) + integer(4, actor)

        with self.serve(source, **options) as (web, game):
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "TransferRole", profession=0)
                self.assignment(client, role, SOURCE)
                client.send(11257, integer(1, FIRST_BRANCH))
                self.assertEqual(self.reply(client, 10482), {2: 0})
                self.arrive(client)

                def before_ack():
                    """Reject transfer before the private scene is acknowledged."""
                    client.send(11257, integer(1, FIRST_BRANCH))
                    self.assertEqual(self.reply(client, 10482), {2: 0})

                self.assignment(client, role, PRIVATE, before_ack=before_ack)
                client.send(13032, position(REPORT_POINT))
                self.barrier(client)
                self.assertEqual(self.stage(game, role, REPORT), COMPLETED)
                client.send(11257, integer(1, FIRST_BRANCH))
                self.assertEqual(self.reply(client, 10482), {2: 0})
                client.send(12895, integer(1, REPORT))
                self.assertEqual(self.reply(client, 12550), {1: REPORT, 2: 1})
                client.send(11257, integer(1, SECOND_BRANCH))
                self.assertEqual(self.reply(client, 10482), {2: 0})
                client.send(13032, position(ENTRY))
                self.barrier(client)
                client.send(11257, integer(1, FIRST_BRANCH))
                self.assertEqual(self.reply(client, 10482), {2: 0})
                client.send(13032, position(REPORT_POINT))
                self.barrier(client)
                with closing(sqlite3.connect(self.database)) as database, database:
                    database.execute(
                        "UPDATE global_roles SET scene_instance = ? WHERE character_id = ?", (role + 1, role)
                    )
                client.send(11257, integer(1, FIRST_BRANCH))
                self.assertEqual(self.reply(client, 10482), {2: 0})
                with closing(sqlite3.connect(self.database)) as database, database:
                    database.execute("UPDATE global_roles SET scene_instance = ? WHERE character_id = ?", (role, role))
                    database.execute("UPDATE global_role_stats SET hp = 0 WHERE character_id = ?", (role,))
                client.send(11257, integer(1, FIRST_BRANCH))
                self.assertEqual(self.reply(client, 10482), {2: 0})
                with closing(sqlite3.connect(self.database)) as database, database:
                    database.execute("UPDATE global_role_stats SET hp = max_hp WHERE character_id = ?", (role,))
                    database.execute(
                        "CREATE TRIGGER reject_transfer BEFORE UPDATE OF scene_class ON global_roles "
                        f"WHEN NEW.scene_class = {CITY} BEGIN SELECT RAISE(ABORT, 'transfer rejected'); END"
                    )
                client.send(11257, integer(1, FIRST_BRANCH))
                self.assertEqual(self.reply(client, 10482), {2: 0})
                self.assertIsNone(self.stage(game, role, FIRST_BRANCH))
                self.assertEqual(game.role("local", role)["scene_class"], PRIVATE)
                with closing(sqlite3.connect(self.database)) as database, database:
                    database.execute("DROP TRIGGER reject_transfer")

                client.send(11257, integer(1, FIRST_BRANCH))
                result = self.reply(client, 10482)
                self.assertEqual(result[2], 1)
                self.assert_mission_entry(result[1], FIRST_BRANCH, ACCEPTED)
                self.assertEqual(self.reply(client, 11827), {1: FIRST_BRANCH, 2: 0, 3: ACCEPTED})
                self.assignment(client, role, CITY)
                stored = game.role("local", role)
                self.assertEqual((stored["scene_class"], stored["scene_instance"]), (CITY, 1))
                self.assertEqual(tuple(stored[axis] for axis in "xyz"), CITY_SPAWN)
        with self.serve(source, **options) as (web, game):
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.reply(client, 12354)
                self.assignment(client, role, CITY)
                self.assertEqual(self.stage(game, role, FIRST_BRANCH), ACCEPTED)
                self.assertIsNone(self.stage(game, role, SECOND_BRANCH))
                client.send(11257, integer(1, FIRST_BRANCH))
                self.assertEqual(self.reply(client, 10482), {2: 0})
                client.send(10254, speech(6004))
                self.barrier(client)
                self.assertEqual(self.stage(game, role, FIRST_BRANCH), ACCEPTED)
                client.send(13032, position(RECIPIENT))
                self.barrier(client)
                client.send(12895, integer(1, FIRST_BRANCH))
                self.assertEqual(self.reply(client, 12550), {1: FIRST_BRANCH, 2: 0})
                client.send(10254, speech(6005))
                self.barrier(client)
                self.assertEqual(self.stage(game, role, FIRST_BRANCH), ACCEPTED)
                client.send(10254, speech(6004))
                self.assertEqual(self.reply(client, 11827), {1: FIRST_BRANCH, 2: 0, 3: COMPLETED})
                with closing(sqlite3.connect(self.database)) as database, database:
                    database.execute("UPDATE global_roles SET x = ? WHERE character_id = ?", (CITY_SPAWN[0], role))
                client.send(12895, integer(1, FIRST_BRANCH))
                self.assertEqual(self.reply(client, 12550), {1: FIRST_BRANCH, 2: 0})
                self.assertEqual(self.stage(game, role, FIRST_BRANCH), COMPLETED)
                with closing(sqlite3.connect(self.database)) as database, database:
                    database.execute("UPDATE global_roles SET x = ? WHERE character_id = ?", (RECIPIENT[0], role))
                client.send(12895, integer(1, FIRST_BRANCH))
                self.assertEqual(self.reply(client, 12550), {1: FIRST_BRANCH, 2: 1})
                self.assertEqual(self.stage(game, role, FIRST_BRANCH), TURNED_IN)
                client.send(12895, integer(1, FIRST_BRANCH))
                self.assertEqual(self.reply(client, 12550), {1: FIRST_BRANCH, 2: 0})

    def test_public_delivery_needs_a_prior_report_and_two_real_contacts(self):
        """Move once, persist the destination and require the second conversation after a restart."""
        source, _, city = scenes()
        source = replace(source, npcs=(SceneNpc(6002, 602, SPAWN, 1, 0),))
        options = {"extra_scenes": (city,), "quest": public_delivery()}
        with self.serve(source, **options) as (web, game):
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "CityDelivery")
                self.assignment(client, role, SOURCE)
                client.send(11257, integer(1, FIRST_BRANCH))
                self.assertEqual(self.reply(client, 10482), {2: 0})
                client.send(11257, integer(1, PRIOR))
                self.reply(client, 10482)
                client.send(12895, integer(1, PRIOR))
                self.assertEqual(self.reply(client, 12550), {1: PRIOR, 2: 1})
                client.send(11257, integer(1, FIRST_BRANCH))
                self.assert_mission_entry(self.reply(client, 10482)[1], FIRST_BRANCH, ACCEPTED)
                self.assignment(client, role, CITY)
                self.assertEqual(self.stage(game, role, FIRST_BRANCH), ACCEPTED)
        with self.serve(source, **options) as (web, game):
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.reply(client, 12354)
                self.assignment(client, role, CITY)
                client.send(12895, integer(1, FIRST_BRANCH))
                self.assertEqual(self.reply(client, 12550), {1: FIRST_BRANCH, 2: 0})
                client.send(13032, position(RECIPIENT))
                self.barrier(client)
                client.send(10254, integer(1, FIRST_BRANCH) + integer(3, 3) + integer(4, 6004))
                self.assertEqual(self.reply(client, 11827), {1: FIRST_BRANCH, 2: 0, 3: COMPLETED})
                client.send(12895, integer(1, FIRST_BRANCH))
                self.assertEqual(self.reply(client, 12550), {1: FIRST_BRANCH, 2: 1})
                self.assertEqual(self.stage(game, role, FIRST_BRANCH), TURNED_IN)

    def test_arrival_acknowledgement_precedes_destination_speech(self):
        """Require scene acknowledgement even when arriving directly beside the recipient."""
        source, private, city = scenes()
        city = replace(city, spawn=RECIPIENT)
        options = {"extra_scenes": (private, city), "quest": profile()}
        speech = integer(1, SECOND_BRANCH) + integer(3, 3) + integer(4, 6004)
        with self.serve(source, **options) as (web, game):
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "SecondTransfer")
                self.assignment(client, role, SOURCE)
                self.arrive(client)
                self.assignment(client, role, PRIVATE)
                client.send(13032, position(REPORT_POINT))
                self.barrier(client)
                client.send(12895, integer(1, REPORT))
                self.assertEqual(self.reply(client, 12550), {1: REPORT, 2: 1})
                client.send(11257, integer(1, SECOND_BRANCH))
                self.assert_mission_entry(self.reply(client, 10482)[1], SECOND_BRANCH, ACCEPTED)

                def before_ack():
                    """Keep the delivered objective active before acknowledgement."""
                    client.send(10254, speech)
                    self.barrier(client)
                    self.assertEqual(self.stage(game, role, SECOND_BRANCH), ACCEPTED)

                self.assignment(client, role, CITY, before_ack=before_ack)
                client.send(10254, speech)
                self.assertEqual(self.reply(client, 11827), {1: SECOND_BRANCH, 2: 0, 3: COMPLETED})


def test_profile_preserves_profession_zero():
    """Parse a valid route with the zero-valued profession."""
    branches = parse_missions(profile())
    assert branches[FIRST_BRANCH].transfer_profession == 0
    assert branches[SECOND_BRANCH].transfer_profession == 1
