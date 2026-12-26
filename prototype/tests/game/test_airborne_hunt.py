"""Exercise airborne mission combat with a server-confirmed flight above the ground."""

from dataclasses import replace
from unittest.mock import patch

import pytest
import test_global_game as fixture
import test_personal_open_defeats as personal
from loopback_client import position
from protocol.fixture_fields import integer
from test_daily_mission_attempts import DAY, select
from test_ground_survey import PUBLIC
from test_guild_commissions import send
from test_read_message_quest import packets_through_heartbeat

from pwm.db import missions
from pwm.game.global_combat import SHOW_DAMAGE, USE_SKILL
from pwm.game.global_flight import FLIGHT_DATA, LAND, TAKEOFF
from pwm.game.global_game import MOVE, SceneNpc
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_COMMIT
from pwm.game.global_world_time import DAY_SECONDS

ACTORS = personal.ACTORS[:2]
SKILL = 42001


def encounter(height=3.5, *, flight=True):
    """Offer two targets close enough to hit from the ground in the absence of a flight gate.

    Args:
        height: Y coordinate for both targets.
        flight: Whether the world allows takeoff.

    Returns:
        Public scene, daily objective and controlled attack data.
    """
    host = SceneNpc(personal.GIVER, personal.CONTACT, PUBLIC.spawn, 1, 1)
    group = tuple(SceneNpc(key, personal.MONSTER, (1.25, height, 0.25), 1, 2) for key in ACTORS)
    scene = replace(
        PUBLIC, npcs=(host, *group), practice_flight={"aircraft_id": 100, "profession": 1} if flight else None
    )
    contact = {"position": list(scene.spawn), "radius": 2.5, "data_id": host.data_id}
    quest = personal.QUESTS[0] | {
        "npc": contact,
        "turn_in_npc": contact,
        "scene_class": scene.class_id,
        "repeat_daily": True,
        "can_abandon": False,
        "action": {"loot": personal.QUESTS[0]["action"]["loot"] | {"airborne": True}},
    }
    combat = personal.COMBAT | {
        "targets": [t | {"scene_class": scene.class_id} for t in personal.COMBAT["targets"][:2]]
    }
    return scene, quest, combat


@pytest.mark.parametrize("height,flight", [(2.5, True), (8.6, True), (3.5, False)])
def test_air_target_requires_clearance_and_an_authorized_map(tmp_path, height, flight):
    """Reject underground, over-ceiling and forbidden encounters before launch."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "invalid.sqlite3"
    scene, quest, combat = encounter(height, flight=flight)
    with (
        pytest.raises(ValueError, match="airborne"),
        case.serve(scene, quest=quest, combat=combat, starting_stats=fixture.LAB_STARTING_STATS),
    ):
        pytest.fail("Aerial targets must be reachable")


def test_aerial_credit_requires_flight_on_each_hit_and_resets_at_new_admission(tmp_path):
    """Refuse grounded strikes, resume in flight and pay only after distinct defeats."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "mission-air.sqlite3"
    scene, quest, combat = encounter()
    key = quest["mission_id"]

    def hit(client, actor):
        """Return whether a real target took damage."""
        result = send(case, client, USE_SKILL, ((1, SKILL), (2, actor)))
        return any(code == SHOW_DAMAGE for code, _ in result)

    with (
        patch("pwm.game.global_game.time_ns", return_value=1_000_000_000) as clock,
        case.serve(scene, quest=quest, combat=combat, starting_stats=fixture.LAB_STARTING_STATS) as (web, game),
    ):
        web.clock = lambda: DAY
        role = game.create_role("local", "Cloud", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        with select(case, web, game, role) as client:
            send(case, client, MISSION_ACCEPT, ((1, key),))
            assert not hit(client, ACTORS[0])
            client.send(TAKEOFF, position(scene.spawn) + integer(4, 100))
            assert any(op == FLIGHT_DATA for op, _ in packets_through_heartbeat(client))
            client.send(MOVE, position(scene.spawn))
            packets_through_heartbeat(client)
            clock.return_value += 1_000_000_000
            assert not hit(client, ACTORS[0])
            client.send(MOVE, position((1.25, 3.5, 0.25)))
            packets_through_heartbeat(client)
            clock.return_value += 1_000_000_000
            assert hit(client, ACTORS[0])
        with select(case, web, game, role) as client:
            clock.return_value += 1_000_000_000
            assert not hit(client, ACTORS[0])
            assert hit(client, ACTORS[1])
            client.send(LAND, position((1.25, 2.5, 0.25)) + integer(4, 100))
            assert any(op == FLIGHT_DATA for op, _ in packets_through_heartbeat(client))
            send(case, client, MISSION_COMMIT, ((1, key),))
            with web.transaction() as db:
                assert missions.mission_stage(db, role, key) == missions.TURNED_IN
            web.clock = lambda: DAY + DAY_SECONDS
            send(case, client, MISSION_ACCEPT, ((1, key),))
            with web.transaction() as db:
                assert missions.mission_stage(db, role, key) == missions.ACCEPTED
            clock.return_value += 1_000_000_000
            assert not hit(client, ACTORS[0])
