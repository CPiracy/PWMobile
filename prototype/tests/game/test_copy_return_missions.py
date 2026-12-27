"""Exercise a completed copy's confirmed public return using authored fixtures."""

import struct
from contextlib import ExitStack
from dataclasses import replace
from functools import partial
from unittest.mock import Mock, patch

import pytest

from pwm.api.local_world import LocalWorldServer
from pwm.config.quests import Quest
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN, mission_stage
from pwm.game.global_game import GameHandler, GlobalGameServer, Scene, SceneNpc
from pwm.game.global_missions import parse_missions, register_copy_route
from pwm.game.navigation import PoleGrid

SOURCE, COPY, NPC, TARGET, SKILL, QUEST = 970501, 970502, 970503, 970504, 970505, 7311
RETURN = (0.25, 2.5, 0.25)
AWAY = (1.25, 2.5, 0.25)
ACCOUNT = "synthetic"


def profile():
    """Provide an authored grounded copy with one opponent and a stationary giver."""
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    grid = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 2.0, 0.5, 10.0, 4, 1) + cell * 4)
    source = Scene(SOURCE, RETURN, ground=grid, require_ground_contact=True, npcs=(SceneNpc(NPC, NPC, RETURN, 1, 0),))
    room = Scene(
        COPY,
        AWAY,
        ground=grid,
        require_ground_contact=True,
        exit_to=SOURCE,
        npcs=(SceneNpc(TARGET, TARGET, (1.75, 2.5, 0.25), 1, 2),),
    )
    quest = {
        "mission_id": QUEST,
        "scene_class": SOURCE,
        "npc": {"data_id": NPC, "position": list(RETURN), "radius": 0.2},
        "action": {
            "copy_scene": {
                "scene_class": COPY,
                "min_level": 1,
                "profession": 1,
                "excluded_missions": [],
                "defeat_targets": [TARGET],
                "return_position": list(RETURN),
            }
        },
        "turn_in_on_return": True,
        "experience": 13,
    }
    return source, room, quest


def connect_handler(world, game, role, *, account=ACCOUNT):
    """Provide an in-process handler with a real role and valid session state.

    Args:
        world: Local database owner.
        game: Active server state.
        role: Stored role this handler will acknowledge.
        account: Account owning the role.

    Returns:
        Game handler with publication captured as a mock.
    """
    saved = game.role(account, role)
    handler = object.__new__(GameHandler)
    handler.server, handler.scene = game, game.scenes[saved["scene_class"]]
    handler.account, handler.role_id = world.accounts[account], role
    handler.request = object()
    handler.account.game_socket = handler.request
    handler.account.token = handler.token = "synthetic-session"
    handler.account.deadline = float("inf")
    handler.position = tuple(saved[axis] for axis in "xyz")
    handler.scene_acknowledged = False
    handler.role_selection_pending = False
    handler.practice_aircraft = handler.airbus_ride = handler.copy_mount = handler.jump_attempt = None
    handler.publish_mission_turn_in = Mock()
    game.connections.add(handler)
    return handler


@pytest.mark.parametrize("restart", [False, True])
def test_copy_reward_requires_confirmed_return_and_only_pays_once(tmp_path, restart):
    """Retain a defeated copy until a verified public return, including after restart.

    Args:
        tmp_path: Isolated world database.
        restart: Whether the server restarts before the return has been acknowledged.
    """
    source, room, quest = profile()
    start_world = partial(
        LocalWorldServer, tmp_path / "synthetic.db", port=0, accounts={ACCOUNT: "x" * 32, "observer": "y" * 32}
    )
    start_game = partial(
        GlobalGameServer,
        port=0,
        scene=source,
        extra_scenes=(room,),
        send_mask=b"synthetic",
        quest=[quest],
        combat={
            "attacks": [
                {"profession": 1, "skill_id": SKILL, "min_level": 1, "damage": 1, "radius": 1, "cooldown_ms": 1}
            ],
            "targets": [{"scene_class": COPY, "server_id": TARGET, "hp": 1, "requires_mission": QUEST}],
        },
        starting_stats={"1:0": {"max_hp": 100, "max_mp": 50, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}},
    )
    with ExitStack() as stack:
        world = stack.enter_context(start_world())
        game = stack.enter_context(start_game(world))
        first = game.create_role(ACCOUNT, "Traveler", {2: 0, 3: 1}, [])["id"]
        second = game.create_role("observer", "Witness", {2: 0, 3: 1}, [])["id"]
        parsed = game.missions[QUEST]
        assert game.change_mission(ACCOUNT, first, parsed, commit=False) is True
        assert game.change_mission(ACCOUNT, first, parsed, commit=True) is None
        saved = game.role(ACCOUNT, first)
        assert game.persist_scene_entry(ACCOUNT, saved, room, position=room.spawn)
        saved = game.role(ACCOUNT, first)
        assert game.persist_scene_entry(ACCOUNT, saved, source, position=RETURN, explicit_leave=True)

        handler = connect_handler(world, game, first)
        try:
            handler.scene_acknowledged = True
            handler.complete_return_missions()
            handler.publish_mission_turn_in.assert_not_called()
        finally:
            game.connections.remove(handler)
        with world.transaction() as database:
            assert mission_stage(database, first, QUEST) == ACCEPTED

        saved = game.role(ACCOUNT, first)
        assert game.persist_scene_entry(ACCOUNT, saved, room, position=room.spawn)
        assert game.attack(ACCOUNT, first, room, SKILL, TARGET) is not None
        with world.transaction() as database:
            assert mission_stage(database, first, QUEST) == COMPLETED
        assert game.role(ACCOUNT, first)["scene_class"] == SOURCE
        assert game.role(ACCOUNT, first)["experience"] == 0
        assert game.change_mission(ACCOUNT, first, parsed, commit=True) is None
        handler = connect_handler(world, game, first)
        try:
            handler.complete_return_missions()
            handler.publish_mission_turn_in.assert_not_called()
        finally:
            game.connections.remove(handler)
        if restart:
            stack.close()
            world = stack.enter_context(start_world())
            game = stack.enter_context(start_game(world))

        observer = connect_handler(world, game, second, account="observer")
        try:
            observer.scene_acknowledged = True
            observer.complete_return_missions()
            observer.publish_mission_turn_in.assert_not_called()
        finally:
            game.connections.remove(observer)

        assert game.save_position(ACCOUNT, first, AWAY, scene=source, ground_profile=source.ground_profile)
        handler = connect_handler(world, game, first)
        try:
            handler.scene_acknowledged = True
            assert handler.position == AWAY
            with patch.object(world, "transaction", wraps=world.transaction) as transactions:
                handler.complete_return_missions()
            assert not any(call.kwargs.get("write") for call in transactions.call_args_list)
            handler.publish_mission_turn_in.assert_not_called()
            assert game.role(ACCOUNT, first)["experience"] == 0
        finally:
            game.connections.remove(handler)
        assert game.save_position(ACCOUNT, first, RETURN, scene=source, ground_profile=source.ground_profile)
        handler = connect_handler(world, game, first)
        try:
            handler.scene_acknowledged = True
            handler.complete_return_missions()
            handler.publish_mission_turn_in.assert_called_once()
            handler.complete_return_missions()
            handler.publish_mission_turn_in.assert_called_once()
        finally:
            game.connections.remove(handler)
        assert game.role(ACCOUNT, first)["experience"] == 13
        assert game.role("observer", second)["experience"] == 0
        with world.transaction() as database:
            assert mission_stage(database, first, QUEST) == TURNED_IN
            assert mission_stage(database, second, QUEST) is None


@pytest.mark.parametrize("problem", ["no_target", "other_npc", "wrong_return", "missing_return"])
def test_return_turn_in_requires_a_simple_copy_and_checked_report(problem):
    """Refuse an unsupported battle profile or inaccessible return contact.

    Args:
        problem: Invalid variation of the synthetic copy.
    """
    source, room, quest = profile()
    copy = quest["action"]["copy_scene"]
    if problem == "wrong_return":
        copy["return_position"] = list(AWAY)
        parsed = parse_missions([quest])[QUEST]
        with pytest.raises(ValueError):
            register_copy_route(parsed, {SOURCE: source, COPY: room}, {}, {})
        return
    if problem == "no_target":
        copy["defeat_targets"] = []
    elif problem == "other_npc":
        quest["turn_in_npc"] = quest["npc"] | {"data_id": NPC + 1}
    else:
        del copy["return_position"]
    with pytest.raises(ValueError):
        parse_missions([quest])


@pytest.mark.parametrize("private", [False, True])
def test_multi_target_return_needs_a_private_scene(private):
    """Check the room owner at route registration, once its roster is available.

    Args:
        private: Whether the destination is reserved for the individual role.
    """
    source, room, quest = profile()
    other = SceneNpc(TARGET + 1, TARGET + 1, (0.75, 2.5, 0.25), 1, 2)
    room = replace(room, personal_copy=private, npcs=(*room.npcs, other))
    quest["action"]["copy_scene"]["defeat_targets"] = [TARGET, TARGET + 1]
    parsed = parse_missions([quest])[QUEST]
    scenes = {SOURCE: source, COPY: room}
    if private:
        register_copy_route(parsed, scenes, {}, {})
    else:
        with pytest.raises(ValueError, match="checked public return"):
            register_copy_route(parsed, scenes, {}, {})


def test_authored_return_flag_survives_profile_resolution():
    """Preserve the opt-in flag and its validated copy route in the authored schema."""
    _, _, quest = profile()
    resolved = Quest.model_validate(quest).model_dump(exclude_none=True)
    parsed = parse_missions([resolved])[QUEST]
    assert parsed.turn_in_on_return
    assert parsed.copy_scene.return_position == RETURN
