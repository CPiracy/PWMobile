"""Exercise a self-authored grounded mission route between two public cities."""

import struct
from dataclasses import replace
from functools import partial
from threading import RLock
from unittest.mock import Mock

import pytest
from protocol.fixture_fields import integer

from pwm.api.local_world import LocalWorldServer
from pwm.config.scenes import Portal
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN, mission_stage
from pwm.game.global_game import GameHandler, GlobalGameServer, Scene, SceneNpc
from pwm.game.global_missions import MISSION_COMMIT
from pwm.game.navigation import PoleGrid

SOURCE, CITY, GUIDE, REPORT = 970701, 970702, 970703, 970704
PRIOR, LETTER, WALK = 7341, 7342, 7343
SPAWN, DEPARTURE = (0.25, 2.5, 0.25), (1.25, 2.5, 0.25)
ENTRY, TARGET, REPORT_POINT = (0.25, 4.0, 0.25), (1.25, 4.0, 0.25), (2.25, 4.0, 0.25)
ACCOUNT = "synthetic"


def profile(destination=ENTRY):
    """Provide two independent public maps, a letter, and a distinct walk objective.

    Args:
        destination: Authored position reached by the portal in the second city.

    Returns:
        Source scene, destination scene and ordered mission profiles.
    """
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 3.0, 0.5, 10.0, 6, 1)
    source = Scene(
        SOURCE,
        SPAWN,
        ground=PoleGrid(header + struct.pack("<IBBHH", 0, 1, 0, 250, 200) * 6),
        require_ground_contact=True,
        npcs=(SceneNpc(GUIDE, GUIDE, SPAWN, 1, 0),),
        mission_portal={
            "portal_id": 1,
            "mission_id": WALK,
            "source": list(DEPARTURE),
            "radius": 0.2,
            "destination_scene": CITY,
            "destination": list(destination),
        },
    )
    city = Scene(
        CITY,
        ENTRY,
        ground=PoleGrid(header + struct.pack("<IBBHH", 0, 1, 0, 400, 350) * 6),
        require_ground_contact=True,
        npcs=(SceneNpc(REPORT, REPORT, REPORT_POINT, 1, 0),),
    )
    quests = [
        {
            "mission_id": PRIOR,
            "scene_class": SOURCE,
            "npc": {"data_id": GUIDE, "position": list(SPAWN), "radius": 0.2},
            "action": {"complete_on_accept": True},
            "auto_accept_next": LETTER,
        },
        {
            "mission_id": LETTER,
            "scene_class": SOURCE,
            "npc": None,
            "action": {"read_message": True},
            "auto_accept_next": WALK,
        },
        {
            "mission_id": WALK,
            "scene_class": CITY,
            "npc": None,
            "action": {"position": list(TARGET), "radius": 0.2},
            "turn_in_npc": {"data_id": REPORT, "position": list(REPORT_POINT), "radius": 0.2},
            "experience": 13,
        },
    ]
    return source, city, quests


def prepare_handler(world, game, account, role):
    """Represent an authenticated local handler while capturing scene publications.

    Args:
        world: Local database with the role.
        game: Active in-process game server.
        account: Verified account owning the character.
        role: Character receiving a scene.

    Returns:
        Live handler whose network replies are captured without a TCP client.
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
    handler.scene_acknowledged = True
    handler.role_selection_pending = False
    handler.practice_aircraft = handler.airbus_ride = handler.copy_mount = handler.jump_attempt = None
    handler.reply = Mock()
    handler.publish_completed_mission = Mock()
    handler.publish_mission_turn_in = Mock()

    def assign_scene(saved, *, destination, entry_position=None):
        """Capture a scene assignment already committed by the authorized transition."""
        assert saved["scene_class"] == destination.class_id
        assert tuple(saved[axis] for axis in "xyz") == tuple(entry_position)
        handler.scene = destination
        handler.position = tuple(entry_position)
        handler.scene_acknowledged = False

    handler.enter_scene = Mock(side_effect=assign_scene)
    game.connections.add(handler)
    return handler


def walk(game, handler, point, *, progress=True):
    """Save a checked continuous step in the handler's current acknowledged map."""
    assert handler.scene.accepts_move(handler.position, point)
    result = game.save_position(
        handler.account.id,
        handler.role_id,
        point,
        scene=handler.scene,
        ground_profile=handler.scene.ground_profile,
        mission_progress=progress and handler.scene_acknowledged,
        move_from=handler.position,
    )
    assert result is not None
    handler.position = point


def test_letter_portal_requires_active_mission_and_arrival_walk_after_restart(tmp_path):
    """Keep the objective active until the owner walks and reports in the other city.

    Args:
        tmp_path: Isolated database directory preserved through the restart.
    """
    source, city, quests = profile()
    assert source.supports_public_recovery and source.supports_public_lines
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
        with world.transaction() as database:
            assert mission_stage(database, first, WALK) is None
        handler = prepare_handler(world, game, ACCOUNT, first)
        try:
            walk(game, handler, DEPARTURE)
            handler.use_mission_portal(1)
            handler.enter_scene.assert_not_called()
            walk(game, handler, SPAWN)
            assert game.change_mission(ACCOUNT, first, game.missions[PRIOR], commit=False) is True
            assert game.change_mission(ACCOUNT, first, game.missions[PRIOR], commit=True) is not None
            handler.confirm_read_message(game.missions[LETTER])
            assert game.change_mission(ACCOUNT, first, game.missions[LETTER], commit=True, reading_handler=handler)
            handler.use_mission_portal(1)
            handler.enter_scene.assert_not_called()
            walk(game, handler, DEPARTURE)
            handler.scene_acknowledged = False
            handler.use_mission_portal(1)
            handler.enter_scene.assert_not_called()
            handler.scene_acknowledged = True
            with world.transaction(write=True) as database:
                database.connection().exec_driver_sql(
                    "CREATE TRIGGER reject_city_assignment BEFORE UPDATE OF scene_class ON global_roles "
                    "BEGIN SELECT RAISE(ABORT, 'fixture rejected destination'); END"
                )
            handler.use_mission_portal(1)
            handler.enter_scene.assert_not_called()
            assert game.role(ACCOUNT, first)["scene_class"] == SOURCE
            with world.transaction(write=True) as database:
                assert mission_stage(database, first, WALK) == ACCEPTED
                database.connection().exec_driver_sql("DROP TRIGGER reject_city_assignment")
            handler.use_mission_portal(1)
            handler.enter_scene.assert_called_once()
            assert handler.scene is city and handler.position == ENTRY
            with world.transaction() as database:
                assert mission_stage(database, first, WALK) == ACCEPTED
                assert mission_stage(database, second, WALK) is None
            assert game.role(ACCOUNT, first)["experience"] == 0
        finally:
            game.connections.remove(handler)
        witness = prepare_handler(world, game, "witness", second)
        try:
            walk(game, witness, DEPARTURE)
            witness.use_mission_portal(1)
            witness.enter_scene.assert_not_called()
        finally:
            game.connections.remove(witness)

    with start_world() as world, start_game(world) as game:
        handler = prepare_handler(world, game, ACCOUNT, first)
        try:
            assert handler.scene is city and handler.position == ENTRY
            handler.mission_request(MISSION_COMMIT, integer(1, WALK))
            handler.publish_mission_turn_in.assert_not_called()
            with world.transaction() as database:
                assert mission_stage(database, first, WALK) == ACCEPTED
            walk(game, handler, TARGET)
            with world.transaction() as database:
                assert mission_stage(database, first, WALK) == COMPLETED
            handler.mission_request(MISSION_COMMIT, integer(1, WALK))
            handler.publish_mission_turn_in.assert_not_called()
            walk(game, handler, REPORT_POINT)
            handler.mission_request(MISSION_COMMIT, integer(1, WALK))
            handler.publish_mission_turn_in.assert_called_once()
            handler.mission_request(MISSION_COMMIT, integer(1, WALK))
            handler.publish_mission_turn_in.assert_called_once()
        finally:
            game.connections.remove(handler)
        assert game.role(ACCOUNT, first)["experience"] == 13
        assert game.role("witness", second)["experience"] == 0
        with world.transaction() as database:
            assert mission_stage(database, first, WALK) == TURNED_IN
            assert mission_stage(database, second, WALK) is None


@pytest.mark.parametrize("destination", [TARGET, (0.25, 100, 0.25)])
def test_cross_city_portal_cannot_land_in_the_target_or_outside_ground(tmp_path, destination):
    """Reject shortcuts to the objective and ungrounded destination points."""
    source, city, quests = profile(destination)
    with LocalWorldServer(tmp_path / "synthetic.db", port=0, accounts={ACCOUNT: "x" * 32}) as world:
        with pytest.raises(ValueError):
            GlobalGameServer(world, 0, source, extra_scenes=(city,), send_mask=b"synthetic", quest=quests)


def test_cross_city_portal_schema_preserves_destination():
    """Preserve the authored public destination through the profile model."""
    portal = Portal(
        portal_id=1,
        mission_id=WALK,
        source=list(DEPARTURE),
        radius=0.2,
        destination=list(ENTRY),
        destination_scene=CITY,
    )
    assert portal.model_dump(exclude_none=True)["destination_scene"] == CITY


def test_same_scene_portal_still_publishes_position_without_mission_progress(tmp_path):
    """Keep the original local portal contract when no destination scene is authored.

    Args:
        tmp_path: Isolated database directory.
    """
    source, _, _ = profile()
    source = replace(
        source,
        mission_portal={
            "portal_id": 1,
            "mission_id": WALK,
            "source": list(SPAWN),
            "radius": 0.2,
            "destination": list(DEPARTURE),
        },
    )
    assert not source.supports_public_recovery
    quest = {
        "mission_id": WALK,
        "scene_class": SOURCE,
        "npc": {"data_id": GUIDE, "position": list(SPAWN), "radius": 0.2},
        "action": {"position": list(DEPARTURE), "radius": 0.2},
    }
    with (
        LocalWorldServer(tmp_path / "synthetic.db", port=0, accounts={ACCOUNT: "x" * 32}) as world,
        GlobalGameServer(
            world,
            0,
            source,
            send_mask=b"synthetic",
            quest=[quest],
            starting_stats={
                "1:0": {"max_hp": 100, "max_mp": 50, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}
            },
        ) as game,
    ):
        role = game.create_role(ACCOUNT, "LocalTraveler", {2: 0, 3: 1}, [])["id"]
        assert game.change_mission(ACCOUNT, role, game.missions[WALK], commit=False) is True
        handler = prepare_handler(world, game, ACCOUNT, role)
        try:
            walk(game, handler, SPAWN, progress=False)
            handler.client_move_serial = 1
            handler.send_lock = RLock()
            handler.scene_player = None
            handler.write_reply = Mock()
            handler.publish_scene_movement = Mock()
            handler.use_mission_portal(1)
            assert handler.position == DEPARTURE
            assert handler.client_move_serial == 2
            assert handler.write_reply.call_count == 2
            handler.enter_scene.assert_not_called()
            handler.publish_scene_movement.assert_called_once()
            with world.transaction() as database:
                assert mission_stage(database, role, WALK) == ACCEPTED
        finally:
            game.connections.remove(handler)
