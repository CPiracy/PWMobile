"""Fly a checked survey and play its delayed personal encounter on the mounted profile."""

from unittest.mock import patch

from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock, fields
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from loopback_client import position
from protocol.fixture_fields import integer
from sqlalchemy import text
from test_read_message_quest import packets_through_heartbeat

from pwm.db import missions, roles
from pwm.game.global_flight import FLIGHT_DATA, LAND, TAKEOFF, practice_surface
from pwm.game.global_game import MOVE
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE, MissionArea

SURVEY, ENCOUNTER = 2780, 2773


def test_native_flight_survey_opens_just_its_own_delayed_battle(tmp_path):
    """Confirm real flight, the checked entrance, a specific victory and one payment."""
    clock = Clock(440_000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "flight-survey.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        role = game.create_role("first", "SurveyWing", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        scene = game.scenes[34]
        with game.world.transaction(write=True) as db:
            assert roles.update_role_position(db, "first", role, scene.spawn, scene, scene.ground_profile)
            db.execute(text("UPDATE global_role_stats SET level = 38 WHERE character_id = :role"), {"role": role})
        survey, fight = (game.missions[key] for key in (SURVEY, ENCOUNTER))
        assert survey.airborne_survey
        assert (fight.npc.data_id, fight.turn_in_npc.data_id, fight.copy_scene.scene_class) == (5609, 9006, 245)
        aircraft = scene.practice_flight.aircraft_id
        floor = practice_surface(scene.ground, survey.action.position, highest=scene.practice_flight.highest_surface)
        with selected(game, clock, "first", role) as career:
            career.walk(MissionArea(floor, 0.1))
            current = career.role()
            point = tuple(current[axis] for axis in "xyz")
            career.client.send(MOVE, position(survey.action.position))
            packets_through_heartbeat(career.client)
            assert career.stage(SURVEY) is None
            assert not fields(career.request(MISSION_SPECIAL_OPERATE, (1, ENCOUNTER)), 10954)
            career.client.send(TAKEOFF, position(point) + integer(4, aircraft))
            assert fields(packets_through_heartbeat(career.client), FLIGHT_DATA)
            career.client.send(MOVE, position(survey.action.position))
            packets_through_heartbeat(career.client)
            assert career.stage(SURVEY) == missions.TURNED_IN
            assert career.stage(ENCOUNTER) == missions.ACCEPTED
            assert not fields(career.request(MISSION_SPECIAL_OPERATE, (1, ENCOUNTER)), 10954)
            career.client.send(LAND, position(floor) + integer(4, aircraft))
            assert fields(packets_through_heartbeat(career.client), FLIGHT_DATA)
            career.walk(fight.npc.area)
            career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, ENCOUNTER)), 245)
            (target_id,) = fight.copy_scene.defeat_targets
            actor = next(npc for npc in career.scene().npcs if npc.server_id == target_id)
            assert actor.data_id == 8032
            result = career.victory(actor, target_id, game.combat_targets[245, target_id].hp)
            career.acknowledge(result, 34)
            assert career.stage(ENCOUNTER) == missions.COMPLETED
            career.walk(fight.turn_in_npc.area)
            career.commit(ENCOUNTER)
            career.commit(ENCOUNTER, False)
            assert career.stage(ENCOUNTER) == missions.TURNED_IN
