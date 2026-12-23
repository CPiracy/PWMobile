"""Exercise ordinary and personal reports on precisely placed navigation surfaces."""

import struct
from dataclasses import replace

import pytest
from protocol.fixture_fields import integer
from test_city_mission_portal import (
    ACCOUNT,
    DEPARTURE,
    ENTRY,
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
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_COMMIT, MissionArea
from pwm.game.navigation import PoleGrid, wire_height

STATS = {"1:0": {"max_hp": 100, "max_mp": 50, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}}


@pytest.mark.parametrize(
    "contact_height, spawn_height, can_report",
    [(4.0, 4.0, True), (6.0, 6.0, False), (4.0, 6.0, False)],
)
def test_public_report_requires_the_visible_npc_floor(tmp_path, contact_height, spawn_height, can_report):
    """Match the actual visible actor even when a malformed contact has the same XZ.

    Args:
        tmp_path: Disposable world database.
        contact_height: Authored public contact floor, correct or conflicting.
        spawn_height: Layer where the resident begins.
        can_report: Whether the resident is on the actor's reachable layer.
    """
    source, city, quests = temporary_profile()
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 3.0, 0.5, 10.0, 6, 1)
    layered = struct.pack("<IBBHHHH", 0, 2, 0, 400, 350, 600, 550)
    public = (0.25 + 1e-8, 4.0, 0.25 + 1e-8)
    actor = replace(city.npcs[0], position=public)
    initial = (wire_height(public[0]), spawn_height, wire_height(public[2]))
    assert initial[0] != public[0] and initial[2] != public[2]
    city = replace(city, ground=PoleGrid(header + layered * 6), spawn=initial, npcs=(actor,))
    source = replace(source, mission_portal=replace(source.mission_portals[0], destination=initial))
    quests[2]["action"]["position"][1] = spawn_height
    quests[2]["turn_in_npc"]["position"][1] = spawn_height
    quests[3]["npc"]["position"] = [public[0], contact_height, public[2]]

    with (
        LocalWorldServer(tmp_path / "synthetic.db", port=0, accounts={ACCOUNT: "x" * 32}) as world,
        GlobalGameServer(
            world, 0, city, extra_scenes=(source,), send_mask=b"synthetic", quest=quests, starting_stats=STATS
        ) as game,
    ):
        role = game.create_role(ACCOUNT, "Resident", {2: 0, 3: 1}, [])["id"]
        handler = prepare_handler(world, game, ACCOUNT, role)
        try:
            assert handler.personal_contact(actor) == actor
            assert city.reaches_objective(handler.position, MissionArea(public, 0.2)) is can_report
            handler.mission_request(MISSION_ACCEPT, integer(1, PUBLIC))
            with world.transaction() as database:
                assert mission_stage(database, role, PUBLIC) == (COMPLETED if can_report else None)
            handler.mission_request(MISSION_COMMIT, integer(1, PUBLIC))
            with world.transaction() as database:
                assert mission_stage(database, role, PUBLIC) == (TURNED_IN if can_report else None)
            assert game.role(ACCOUNT, role)["experience"] == (5 if can_report else 0)
        finally:
            game.connections.remove(handler)


def test_temporary_report_accepts_its_float32_position_after_portal(tmp_path):
    """Keep the legitimate personally moved contact payable after ordinary movement.

    Args:
        tmp_path: Disposable world database.
    """
    source, city, quests = temporary_profile()
    actor = city.npcs[0]
    report = (REPORT_POINT[0] + 1e-7, REPORT_POINT[1], REPORT_POINT[2] + 1e-8)
    decoded = tuple(map(wire_height, report))
    assert decoded != report
    quests[2]["turn_in_npc"]["position"] = list(report)
    with (
        LocalWorldServer(tmp_path / "synthetic.db", port=0, accounts={ACCOUNT: "x" * 32}) as world,
        GlobalGameServer(
            world, 0, source, extra_scenes=(city,), send_mask=b"synthetic", quest=quests, starting_stats=STATS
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
            assert handler.scene is city and handler.position == ENTRY
            handler.scene_acknowledged = True
            assert handler.personal_contact(actor).position == report
            walk(game, handler, TARGET)
            walk(game, handler, decoded)
            handler.mission_request(MISSION_COMMIT, integer(1, WALK))
            with world.transaction() as database:
                assert mission_stage(database, role, WALK) == TURNED_IN
            assert game.role(ACCOUNT, role)["experience"] == 13
            assert handler.personal_contact(actor).position == ENTRY
        finally:
            game.connections.remove(handler)
