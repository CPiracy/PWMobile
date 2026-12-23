"""Exercise a temporary personal report actor after a checked public journey."""

from dataclasses import replace
from functools import partial
from unittest.mock import Mock

import pytest
from protocol.fixture_fields import integer
from test_city_mission_portal import (
    ACCOUNT,
    CITY,
    DEPARTURE,
    ENTRY,
    LETTER,
    PRIOR,
    REPORT,
    REPORT_POINT,
    SPAWN,
    TARGET,
    WALK,
    prepare_handler,
    profile,
    walk,
)

from pwm.api.local_world import LocalWorldServer
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN, mission_stage
from pwm.game.global_game import CREATE_NPC, DELETE_OBJECT, GameHandler, GlobalGameServer
from pwm.game.global_missions import MISSION_COMMIT
from pwm.protocol.catalog import command_type

PUBLIC = WALK + 1


def temporary_profile():
    """Use one neutral actor as the public and personal report at different positions."""
    source, city, quests = profile()
    actor = replace(city.npcs[0], position=ENTRY)
    city = replace(city, npcs=(actor,))
    quests[-1]["temporary_report"] = True
    quests.append(
        {
            "mission_id": PUBLIC,
            "prerequisite_id": None,
            "scene_class": CITY,
            "npc": {"data_id": REPORT, "position": list(ENTRY), "radius": 0.2},
            "action": {"complete_on_accept": True},
            "experience": 5,
        }
    )
    return source, city, quests


@pytest.mark.parametrize("restore_completed", [False, True])
def test_temporary_report_is_personal_and_restores_the_public_contact(tmp_path, restore_completed):
    """Move and restore the actor only for the owner of the active journey.

    Args:
        tmp_path: Isolated world database restored after the portal entry.
        restore_completed: Whether the walk is completed before restarting the server.
    """
    source, city, quests = temporary_profile()
    actor = city.npcs[0]
    start_world = partial(
        LocalWorldServer, tmp_path / "synthetic.db", port=0, accounts={ACCOUNT: "x" * 32, "witness": "y" * 32}
    )
    start_game = partial(
        GlobalGameServer,
        port=0,
        scene=source,
        extra_scenes=(city,),
        send_mask=b"synthetic",
        quest=quests,
        starting_stats={"1:0": {"max_hp": 100, "max_mp": 50, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}},
    )
    with start_world() as world, start_game(world) as game:
        first = game.create_role(ACCOUNT, "Traveler", {2: 0, 3: 1}, [])["id"]
        second = game.create_role("witness", "Witness", {2: 0, 3: 1}, [])["id"]
        for account, role in ((ACCOUNT, first), ("witness", second)):
            saved = game.role(account, role)
            assert game.persist_scene_entry(account, saved, city, position=ENTRY)
            assert game.change_mission(account, role, game.missions[PUBLIC], commit=False) is True
        assert game.persist_scene_entry(ACCOUNT, game.role(ACCOUNT, first), source, position=SPAWN)
        handler = prepare_handler(world, game, ACCOUNT, first)
        try:
            assert game.change_mission(ACCOUNT, first, game.missions[PRIOR], commit=False) is True
            assert game.change_mission(ACCOUNT, first, game.missions[PRIOR], commit=True) is not None
            handler.confirm_read_message(game.missions[LETTER])
            assert game.change_mission(ACCOUNT, first, game.missions[LETTER], commit=True, reading_handler=handler)
            walk(game, handler, DEPARTURE)
            handler.use_mission_portal(1)
            handler.enter_scene.assert_called_once()
            assert handler.scene is city
            assert handler.personal_contact(actor).position == REPORT_POINT
            assert game.role(ACCOUNT, first)["experience"] == 0
            if restore_completed:
                handler.scene_acknowledged = True
                walk(game, handler, TARGET)
            with world.transaction() as database:
                assert mission_stage(database, first, WALK) == (COMPLETED if restore_completed else ACCEPTED)
                assert mission_stage(database, second, WALK) is None
        finally:
            game.connections.remove(handler)

    with start_world() as world, start_game(world) as game:
        handler = prepare_handler(world, game, ACCOUNT, first)
        observer = prepare_handler(world, game, "witness", second)
        try:
            assert handler.personal_contact(actor).position == REPORT_POINT
            assert observer.personal_contact(actor).position == ENTRY
            for current, expected in ((handler, REPORT_POINT), (observer, ENTRY)):
                current.reply.reset_mock()
                current.publish_scene_npcs()
                (creation,) = [call.args[1] for call in current.reply.call_args_list if call.args[0] == CREATE_NPC]
                visible = command_type(CREATE_NPC).FromString(creation).f1
                assert (visible.f1, visible.f2, (visible.f3, visible.f4, visible.f5)) == (REPORT, REPORT, expected)
            assert game.change_mission(ACCOUNT, first, game.missions[PUBLIC], commit=True) is None
            assert game.change_mission("witness", second, game.missions[WALK], commit=True) is None
            if not restore_completed:
                walk(game, handler, TARGET)
            with world.transaction() as database:
                assert mission_stage(database, first, WALK) == COMPLETED
            assert handler.personal_contact(actor).position == REPORT_POINT
            walk(game, handler, ENTRY)
            assert game.change_mission(ACCOUNT, first, game.missions[WALK], commit=True) is None
            assert game.change_mission(ACCOUNT, first, game.missions[PUBLIC], commit=True) is None

            walk(game, observer, REPORT_POINT)
            assert game.change_mission("witness", second, game.missions[PUBLIC], commit=True) is None
            walk(game, observer, ENTRY)
            assert game.change_mission("witness", second, game.missions[PUBLIC], commit=True) is not None

            walk(game, handler, REPORT_POINT)
            assert game.change_mission(ACCOUNT, first, game.missions[PUBLIC], commit=True) is None
            handler.publish_mission_turn_in = partial(GameHandler.publish_mission_turn_in, handler)
            handler.publish_experience = Mock()
            handler.publish_bag_slots = Mock()
            handler.sync_mission_function_unlocks = Mock()
            handler.reply.reset_mock()
            handler.mission_request(MISSION_COMMIT, integer(1, WALK))
            updates = [call.args[0] for call in handler.reply.call_args_list]
            assert updates.count(DELETE_OBJECT) == updates.count(CREATE_NPC) == 1
            (creation,) = [call.args[1] for call in handler.reply.call_args_list if call.args[0] == CREATE_NPC]
            visible = command_type(CREATE_NPC).FromString(creation).f1
            assert (visible.f1, visible.f2, (visible.f3, visible.f4, visible.f5)) == (REPORT, REPORT, ENTRY)
            assert handler.personal_contact(actor).position == ENTRY
            assert observer.personal_contact(actor).position == ENTRY
            assert game.change_mission(ACCOUNT, first, game.missions[WALK], commit=True) is None
            assert game.change_mission(ACCOUNT, first, game.missions[PUBLIC], commit=True) is None
            walk(game, handler, ENTRY)
            assert game.change_mission(ACCOUNT, first, game.missions[PUBLIC], commit=True) is not None
            assert game.role(ACCOUNT, first)["experience"] == 18
            assert game.role("witness", second)["experience"] == 5
            with world.transaction() as database:
                assert mission_stage(database, first, WALK) == TURNED_IN
                assert mission_stage(database, first, PUBLIC) == TURNED_IN
                assert mission_stage(database, second, PUBLIC) == TURNED_IN
        finally:
            game.connections.remove(handler)
            game.connections.remove(observer)


@pytest.mark.parametrize(
    "problem", ["no_portal", "hostile", "ambiguous", "same_position", "not_letter", "overlap", "duplicate_personal"]
)
def test_temporary_report_rejects_an_unverified_actor_or_route(tmp_path, problem):
    """Reject an unsupported personal actor or missing automatic letter route."""
    source, city, quests = temporary_profile()
    actor = city.npcs[0]
    if problem == "no_portal":
        source = replace(source, mission_portal=None)
    elif problem == "hostile":
        city = replace(city, npcs=(replace(actor, force=2),))
    elif problem == "ambiguous":
        city = replace(city, npcs=(actor, replace(actor, server_id=actor.server_id + 1)))
    elif problem == "same_position":
        city = replace(city, npcs=(replace(actor, position=REPORT_POINT),))
    elif problem == "overlap":
        quests[-1]["npc"]["radius"] = 3
    elif problem == "duplicate_personal":
        replacement = 10
        quests.extend(
            [
                quests[0]
                | {
                    "mission_id": PRIOR + replacement,
                    "prerequisite_id": None,
                    "auto_accept_next": LETTER + replacement,
                },
                quests[1]
                | {
                    "mission_id": LETTER + replacement,
                    "prerequisite_id": PRIOR + replacement,
                    "auto_accept_next": WALK + replacement,
                },
                quests[2] | {"mission_id": WALK + replacement, "prerequisite_id": LETTER + replacement},
            ]
        )
        portal = source.mission_portals[0]
        source = replace(source, mission_portal=(portal, replace(portal, portal_id=2, mission_id=WALK + replacement)))
    else:
        quests[1]["action"] = {"complete_on_accept": True}
    with LocalWorldServer(tmp_path / "synthetic.db", port=0, accounts={ACCOUNT: "x" * 32}) as world:
        with pytest.raises(ValueError):
            GlobalGameServer(world, 0, source, extra_scenes=(city,), send_mask=b"synthetic", quest=quests)


def test_permanent_recipient_remains_at_the_personal_position_after_report(tmp_path):
    """Keep the original move_recipient lifecycle for ordinary manually accepted quests."""
    _, city, _ = temporary_profile()
    actor = city.npcs[0]
    quest = {
        "mission_id": PUBLIC,
        "scene_class": CITY,
        "npc": {"data_id": REPORT, "position": list(ENTRY), "radius": 0.2},
        "turn_in_npc": {"data_id": REPORT, "position": list(REPORT_POINT), "radius": 0.2},
        "action": {"position": list(TARGET), "radius": 0.2},
        "move_recipient": True,
    }
    with (
        LocalWorldServer(tmp_path / "synthetic.db", port=0, accounts={ACCOUNT: "x" * 32}) as world,
        GlobalGameServer(
            world,
            0,
            city,
            send_mask=b"synthetic",
            quest=[quest],
            starting_stats={
                "1:0": {"max_hp": 100, "max_mp": 50, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}
            },
        ) as game,
    ):
        role = game.create_role(ACCOUNT, "Traveler", {2: 0, 3: 1}, [])["id"]
        handler = prepare_handler(world, game, ACCOUNT, role)
        try:
            assert handler.personal_contact(actor).position == ENTRY
            assert game.change_mission(ACCOUNT, role, game.missions[PUBLIC], commit=False) is True
            assert handler.personal_contact(actor).position == REPORT_POINT
            walk(game, handler, TARGET)
            walk(game, handler, REPORT_POINT)
            assert game.change_mission(ACCOUNT, role, game.missions[PUBLIC], commit=True) is not None
            assert handler.personal_contact(actor).position == REPORT_POINT
        finally:
            game.connections.remove(handler)
