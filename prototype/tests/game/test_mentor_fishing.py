"""Verify that a mentor fishing objective counts only catches at a native fish shoal."""

import test_global_game as fixture
import test_global_practice as practice
from protocol.fixture_fields import integer, scalar_fields
from test_mission_item_operations_tcp import (
    CITY,
    CONTACT,
    CRAFT,
    GATHER_POINT,
    ITEM,
    RECIPIENT,
    REWARD,
    SPAWN,
    packets_for,
)

from pwm.db import missions
from pwm.game.global_craft import CREATE_GATHER, GATHER, LIFE_SKILL_LEVELS, craft_state
from pwm.game.global_game import ENTER_SCENE_OK, Scene, SceneNpc
from pwm.game.global_inventory import BagItem, BagProfile, load_bag
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_PARAM,
)
from pwm.protocol.global_wire import LOGIN_RESULT

FISH, SHOAL, LESSON = 7200, 1, 5246


def test_fishing_counts_confirmed_catches_instead_of_grants_or_herbs(tmp_path):
    """Require a real cast at a ready shoal and charge vigor once per catch."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "mentor-fishing.sqlite3"
    scene = Scene(CITY, SPAWN, npcs=(SceneNpc(600, RECIPIENT, SPAWN, 1, 1),))
    bag = BagProfile(4, {item: BagItem(99, False) for item in (ITEM, REWARD, FISH)})
    fish = CRAFT["source"] | {"pos_id": SHOAL, "item_id": FISH, "skill_type": 1, "vigor": 3, "quantity": 1}
    profile = CRAFT | {"fishing_level": 1, "additional_sources": [fish]}
    lesson = {
        "scene_class": CITY,
        "mission_id": LESSON,
        "prerequisite_id": None,
        "repeat_daily": True,
        "npc": CONTACT,
        "action": {"item_operation": {"kind": "fish", "count_by": "operations", "count": 2}},
    }

    with (
        case.serve(scene, quest=lesson, bag=bag, craft=profile, starting_stats=fixture.LAB_STARTING_STATS) as (
            web,
            game,
        ),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "NativeAngler")
        case.read_scene(client, role, class_id=CITY)
        now = game.world.clock()
        game.world.clock = lambda: now

        def request(message, *values):
            """Read the updates committed before the next heartbeat."""
            if message is not None:
                client.send(message, b"".join(integer(field, value) for field, value in enumerate(values, 1)))
            return practice.GlobalPracticeTest.replies(case, client)

        (levels,) = packets_for(request(ENTER_SCENE_OK, 1), LIFE_SKILL_LEVELS)
        assert levels[1] == 1
        (accepted,) = packets_for(request(MISSION_ACCEPT, LESSON), MISSION_ACCEPT_RESULT)
        assert accepted[2] == 1 and dict(scalar_fields(accepted[1]))[1] == LESSON
        assert game.grant_item("local", role, FISH, 1)
        assert not packets_for(request(GATHER, GATHER_POINT, 0), MISSION_PARAM)
        assert not packets_for(request(GATHER, SHOAL, 1), MISSION_PARAM)
        assert packets_for(request(MISSION_COMMIT, LESSON), MISSION_COMMIT_RESULT) == [{1: LESSON, 2: 0}]
        assert packets_for(request(GATHER, SHOAL, 0), MISSION_PARAM) == [{1: LESSON, 2: 0, 3: 0, 4: 1}]
        assert not packets_for(request(GATHER, SHOAL, 0), MISSION_PARAM)
        with web.transaction() as database:
            assert craft_state(database, role, 10) == (3, 2, 0)
        now += 1
        game.service_actions()
        assert {1: SHOAL, 2: 0, 3: 1} in packets_for(request(None), CREATE_GATHER)
        assert packets_for(request(GATHER, SHOAL, 0), MISSION_PARAM) == [{1: LESSON, 2: 0, 3: 0, 4: 2}]
        assert packets_for(request(MISSION_COMMIT, LESSON), MISSION_COMMIT_RESULT) == [{1: LESSON, 2: 1}]
        assert packets_for(request(MISSION_COMMIT, LESSON), MISSION_COMMIT_RESULT) == [{1: LESSON, 2: 0}]
        with web.transaction() as database:
            assert craft_state(database, role, 10) == (0, 3, 0)
            assert missions.mission_stage(database, role, LESSON) == missions.TURNED_IN
            assert {stack.item_id: stack.quantity for stack in load_bag(database, role).values()} == {ITEM: 2, FISH: 3}
