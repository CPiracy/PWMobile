"""Exercise a bag-owned elixir choice and its saved native selection."""

from functools import partial

import test_global_game as fixture
from test_mission_choice_objectives import send
from test_mission_pickups import CITY, SPAWN, flat_scene
from test_read_message_quest import request_result

from pwm.db import missions
from pwm.game.global_game import ENTER_SCENE_OK, GlobalGameServer
from pwm.game.global_inventory import load_bag
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_ACCEPT_RESULT, MISSION_COMMIT, MISSION_COMMIT_RESULT
from pwm.protocol.global_wire import LOGIN_RESULT

EQUIP_ELIXIR = 11242
ELIXIR_RESULT = 12511


def elixir_rows():
    """Mount Bitter Medicine and one usable, already brewed medicine."""
    actor = flat_scene().npcs[0]
    contact = {"position": list(SPAWN), "radius": 2, "data_id": actor.data_id}
    return [
        dict(
            mission_id=644,
            npc=contact,
            scene_class=CITY,
            prerequisite_id=None,
            action={"item_operation": {"kind": "equip_elixir", "item_id": 6000, "source_id": 6000, "count": 1}},
            entry_items=[{"item_id": 6000, "quantity": 1}],
        )
    ]


def test_equip_elixir_requires_owned_item_and_persists(tmp_path):
    """Treat the exact native selection as one equip, without consuming the potion.

    Args:
        tmp_path: Isolated SQLite store hosting this potion lesson.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "elixir.sqlite3"
    configured = dict(
        quest=elixir_rows(),
        bag={"slots": 2, "items": {"6000": {"bound": True, "max_stack": 99}}},
        starting_stats=fixture.LAB_STARTING_STATS,
        game_factory=partial(GlobalGameServer, scene_players=True),
    )
    with (
        case.serve(flat_scene(), **configured) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "BrewStudent")
        case.read_scene(client, role, class_id=CITY)
        send(client, ENTER_SCENE_OK, 1)
        assert not any(command == ELIXIR_RESULT for command, _ in send(client, EQUIP_ELIXIR, 6000))
        assert request_result(client, MISSION_ACCEPT, 644, MISSION_ACCEPT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, 644, MISSION_COMMIT_RESULT)[2] == 0
        assert not any(command == ELIXIR_RESULT for command, _ in send(client, EQUIP_ELIXIR, 6001))
        assert any(command == ELIXIR_RESULT for command, _ in send(client, EQUIP_ELIXIR, 6000))
        assert request_result(client, MISSION_COMMIT, 644, MISSION_COMMIT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, 644, MISSION_COMMIT_RESULT)[2] == 0
        with game.world.transaction() as db:
            assert missions.has_item_operation(db, role, "equip_elixir", "equip-elixir:644:6000")
            assert {stack.item_id: stack.quantity for stack in load_bag(db, role).values()} == {6000: 1}
