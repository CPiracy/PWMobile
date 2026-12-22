"""Preserve ordinary authored mission progress across temporary profile removal."""

from contextlib import contextmanager

import tomlkit
from test_original_quest_world import quest_profiles as quest_profiles

from pwm.api.local_world import LocalWorldServer
from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options
from pwm.db import missions as store
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import load_bag
from pwm.game.global_missions import MissionSyncList, mission_snapshot
from pwm.game.global_shop import SILVER_COIN, wallet_balance


def test_disabled_missions_restore_progress_and_single_rewards(quest_profiles, tmp_path):
    """Hide removed objectives, restore their stages and keep reward claims durable.

    Args:
        quest_profiles: Independent synthetic scenario and mask fixture.
        tmp_path: Disposable directory for the edited TOML and persistent SQLite world.
    """
    (trade, source), mask = quest_profiles
    document = tomlkit.parse(source.read_text())
    profiles = document["scenario"]["profiles"]
    del profiles["combat"]
    contact = {"data_id": 972101, "position": [0, 0, 0], "radius": 1}
    common = {"scene_class": 972001, "npc": contact, "action": {"complete_on_accept": True}}
    null = {"json_null": True}
    quests = [
        common
        | {
            "mission_id": 7011,
            "npc": null,
            "start_professions": [1],
            "turn_in_npc": contact,
            "prerequisite_id": null,
            "experience": 3,
            "silver": 2,
        },
        common
        | {
            "mission_id": 7012,
            "action": {"position": [2, 0, 0], "radius": 0.5},
            "prerequisite_id": 7011,
            "experience": 5,
            "silver": 3,
        },
        common
        | {
            "mission_id": 7013,
            "prerequisite_id": 7011,
            "experience": 7,
            "silver": 4,
            "items": [{"item_id": 972301, "quantity": 2}],
        },
        common | {"mission_id": 7014, "prerequisite_id": 7013, "experience": 11, "silver": 5},
        common | {"mission_id": 7015, "prerequisite_id": null, "experience": 2, "silver": 1},
    ]
    editable = tmp_path / "edited.toml"
    database = tmp_path / "missions.db"

    @contextmanager
    def serve(quest_list):
        """Load the selected definitions and reopen the same local world."""
        profiles["quest"] = quest_list
        editable.write_text(document.as_string())
        files = ConfigFiles.load([trade, editable])
        _, args = parse_options(
            ["--game-send-mask-file", str(mask)],
            database=database,
            api_port=0,
            game_port=0,
            allow_registration=False,
            require_game=True,
            scenario=resolve_scenario(files),
        )
        primary, options = game_options(args)
        with (
            LocalWorldServer(database, port=0, settings=files.model, accounts={"local": "x" * 32}) as world,
            GlobalGameServer(world, 0, primary, **options) as game,
        ):
            yield world, game

    def read_state(world, game):
        """Read both durable stages and the current profile's published snapshot."""
        with world.transaction() as session:
            stages = {mission: stage for mission, stage, _ in store.snapshot(session, role)}
            snapshot = MissionSyncList.FromString(mission_snapshot(session, game.missions, role, scene_class=972001))
        active = {entry.mission_id: entry.targets[0].state for entry in snapshot.missions}
        done = {key for key in range(7011, 7016) if snapshot.done_flag[key // 32] & (1 << (key % 32))}
        return stages, active, done

    initial = {7011: store.TURNED_IN, 7012: store.ACCEPTED, 7013: store.COMPLETED}
    active = {7012: store.ACCEPTED, 7013: store.COMPLETED}
    with serve(quests) as (world, game):
        role = game.create_role("local", "IndependentCourse", {2: 0, 3: 1}, [])["id"]
        with world.transaction() as session:
            starting_silver = wallet_balance(session, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN])
        assert game.change_mission("local", role, game.missions[7011], commit=True)
        assert game.change_mission("local", role, game.missions[7012], commit=False)
        assert game.change_mission("local", role, game.missions[7013], commit=False)
        assert game.change_mission("local", role, game.missions[7014], commit=False) is None
        assert read_state(world, game) == (initial, active, {7011})

    with serve([quests[-1]]) as (world, game):
        assert read_state(world, game) == (initial, {}, set())
        room = game.scenes[972001]
        assert not game.save_position("local", role, (2, 0, 0), scene=room, mission_progress=True).missions
        assert read_state(world, game) == (initial, {}, set())
        assert game.change_mission("local", role, game.missions[7015], commit=False)
        assert game.change_mission("local", role, game.missions[7015], commit=True)
        assert game.role("local", role)["experience"] == 5

    with serve(quests) as (world, game):
        assert read_state(world, game) == (initial | {7015: store.TURNED_IN}, active, {7011, 7015})
        assert game.change_mission("local", role, game.missions[7011], commit=True) is None
        assert game.change_mission("local", role, game.missions[7014], commit=False) is None
        room = game.scenes[972001]
        assert game.save_position("local", role, (2.25, 0, 0), scene=room, mission_progress=True).missions == (7012,)
        for key in (7012, 7013):
            assert game.change_mission("local", role, game.missions[key], commit=True)
            assert game.change_mission("local", role, game.missions[key], commit=True) is None
        assert game.change_mission("local", role, game.missions[7014], commit=False)
        assert game.change_mission("local", role, game.missions[7014], commit=True)
        assert game.change_mission("local", role, game.missions[7014], commit=True) is None
        completed = {key: store.TURNED_IN for key in range(7011, 7016)}
        assert read_state(world, game) == (completed, {}, set(completed))
        assert game.role("local", role)["experience"] == 28
        with world.transaction() as session:
            assert wallet_balance(session, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN]) == starting_silver + 15
            assert [(stack.item_id, stack.quantity) for stack in load_bag(session, role).values()] == [(972301, 2)]
