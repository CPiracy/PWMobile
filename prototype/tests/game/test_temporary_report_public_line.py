"""Regression for a temporary report on a configured ordinary public line."""

from dataclasses import replace
from unittest.mock import Mock

from protocol.fixture_fields import integer
from test_city_mission_portal import (
    ACCOUNT,
    DEPARTURE,
    LETTER,
    PRIOR,
    REPORT_POINT,
    TARGET,
    WALK,
    prepare_handler,
    walk,
)
from test_temporary_report import PUBLIC, temporary_profile

from pwm.api.local_world import LocalWorldServer
from pwm.db.missions import COMPLETED, TURNED_IN, mission_stage
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_COMMIT


def test_temporary_report_remains_available_after_public_line_switch(tmp_path):
    """Submit a completed personal report in the same city on an enabled secondary line."""
    source, city, quests = temporary_profile()
    city = replace(city, extra_lines=1)
    actor = city.npcs[0]
    with (
        LocalWorldServer(tmp_path / "synthetic.db", port=0, accounts={ACCOUNT: "x" * 32}) as world,
        GlobalGameServer(
            world,
            0,
            source,
            extra_scenes=(city,),
            send_mask=b"synthetic",
            quest=quests,
            starting_stats={
                "1:0": {"max_hp": 100, "max_mp": 50, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}
            },
        ) as game,
    ):
        role = game.create_role(ACCOUNT, "Traveler", {2: 0, 3: 1}, [])["id"]
        handler = prepare_handler(world, game, ACCOUNT, role)
        try:
            assert game.change_mission(ACCOUNT, role, game.missions[PRIOR], commit=False) is True
            assert game.change_mission(ACCOUNT, role, game.missions[PRIOR], commit=True) is not None
            handler.confirm_read_message(game.missions[LETTER])
            assert game.change_mission(ACCOUNT, role, game.missions[LETTER], commit=True, reading_handler=handler)
            walk(game, handler, DEPARTURE)
            handler.use_mission_portal(1)
            assert handler.scene is city
            handler.scene_acknowledged = True
            walk(game, handler, TARGET)
            walk(game, handler, REPORT_POINT)
            with world.transaction() as database:
                assert mission_stage(database, role, WALK) == COMPLETED

            def assign_line(saved, *, destination, entry_position):
                """Commit the ordinary public line assignment and capture its live context."""
                assert game.persist_scene_entry(ACCOUNT, saved, destination, position=entry_position)
                handler.scene = destination
                handler.position = entry_position
                handler.scene_acknowledged = False

            handler.enter_scene = Mock(side_effect=assign_line)
            assert game.switch_public_line(ACCOUNT, role, city.instance + 1)
            handler.scene_acknowledged = True
            assert handler.scene.instance == city.instance + 1
            assert game.role(ACCOUNT, role)["scene_instance"] == handler.scene.instance
            assert handler.personal_contact(actor).position == REPORT_POINT

            handler.mission_request(MISSION_COMMIT, integer(1, WALK))
            with world.transaction() as database:
                assert mission_stage(database, role, WALK) == TURNED_IN
            assert game.role(ACCOUNT, role)["experience"] == game.missions[WALK].experience
        finally:
            game.connections.remove(handler)


def test_public_report_can_be_accepted_at_spawn_without_initial_position_write(tmp_path):
    """Allow an acknowledged base-city role to use its original actor before moving."""
    source, city, quests = temporary_profile()
    with (
        LocalWorldServer(tmp_path / "synthetic.db", port=0, accounts={ACCOUNT: "x" * 32}) as world,
        GlobalGameServer(
            world,
            0,
            city,
            extra_scenes=(source,),
            send_mask=b"synthetic",
            quest=quests,
            starting_stats={
                "1:0": {"max_hp": 100, "max_mp": 50, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}
            },
        ) as game,
    ):
        role = game.create_role(ACCOUNT, "Resident", {2: 0, 3: 1}, [])["id"]
        handler = prepare_handler(world, game, ACCOUNT, role)
        try:
            assert game.role(ACCOUNT, role)["scene_instance"] is None
            assert handler.scene is city
            assert handler.scene_acknowledged
            assert handler.personal_contact(city.npcs[0]) == city.npcs[0]
            handler.mission_request(MISSION_ACCEPT, integer(1, PUBLIC))
            with world.transaction() as database:
                assert mission_stage(database, role, PUBLIC) == COMPLETED
        finally:
            game.connections.remove(handler)
