"""Verify the published original synthetic quest world and its full reward chain."""

import json
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from pathlib import Path

import pytest
import tomlkit
from typer.testing import CliRunner

from pwm import cli
from pwm.api.local_world import LocalWorldServer
from pwm.config.acceptance import acceptance_gaps
from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN, mission_stage, mission_timers, snapshot
from pwm.game.global_game import GameHandler, GlobalGameServer
from pwm.game.global_inventory import load_bag
from pwm.game.global_shop import SILVER_COIN, wallet_balance


@pytest.fixture
def quest_profiles(tmp_path):
    """Select the published synthetic profiles with a disposable mask.

    Args:
        tmp_path: Directory for synthetic startup inputs.

    Returns:
        Ordered profile paths and local mask path.
    """
    examples = Path(__file__).parents[2] / "config/examples"
    mask = tmp_path / "synthetic.bin"
    mask.write_bytes(b"synthetic")
    return [examples / "virtual-trade-test.toml", examples / "original-quest-world-test.toml"], mask


def test_original_quest_world_passes_strict_cli(quest_profiles, tmp_path):
    """Check all six authored missions and virtual stores without opening SQLite.

    Args:
        quest_profiles: Published example inputs.
        tmp_path: Disposable directory for the requested database.
    """
    profiles, mask = quest_profiles
    database = tmp_path / "strict.db"
    arguments = [argument for profile in profiles for argument in ("--config", str(profile))]
    result = CliRunner().invoke(
        cli.app,
        [
            *arguments,
            "--database",
            str(database),
            "--check-acceptance-profile",
            "--",
            "--game-send-mask-file",
            str(mask),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Authored acceptance profile requirements present." in result.output
    assert not database.exists()
    events = [json.loads(line) for line in result.output.splitlines() if line.startswith("{")]
    (inputs,) = [event for event in events if event["event"] == "acceptance_inputs"]
    assert (inputs["scene_count"], inputs["mission_count"]) == (2, 6)
    assert not inputs["recharge_catalog"] and not inputs["test_recharges"]


def test_original_quest_world_completes_each_reward_once(quest_profiles, tmp_path, monkeypatch):
    """Play the authored chain with controlled clocks and durable state.

    Args:
        quest_profiles: Published example inputs.
        tmp_path: Directory for the persistent local world.
        monkeypatch: Fixture controlling the attack cooldown clock.
    """
    profiles, mask = quest_profiles
    files = ConfigFiles.load(profiles)
    database = tmp_path / "quest-world.db"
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
    start_world = partial(LocalWorldServer, database, port=0, settings=files.model, accounts={"local": "x" * 32})
    start_game = partial(GlobalGameServer, port=0, scene=primary, **options)
    now = 100
    monkeypatch.setattr("pwm.game.global_game.time_ns", lambda: now * 1_000_000_000)

    def turn_in(game, mission):
        """Claim a completed mission exactly once.

        Args:
            game: Current local game server.
            mission: Authored mission profile.
        """
        assert game.change_mission("local", role, mission, commit=True) is not None
        assert game.change_mission("local", role, mission, commit=True) is None

    with start_world() as world:
        world.clock = lambda: now
        with start_game(world) as game:
            role = game.create_role("local", "Surveyor", {2: 0, 3: 1}, [])["id"]
            assert game.role("local", role)["scene_class"] == 972001
            assert tuple(game.missions) == (7521, 7522, 7523, 7524, 7525, 7526)
            first, wait, survey, collect, report, final = game.missions.values()
            with world.transaction() as session:
                assert mission_stage(session, role, first.mission_id) == COMPLETED
                starting_silver = wallet_balance(session, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN])
            assert game.change_mission("local", role, wait, commit=False) is None
            turn_in(game, first)
            assert game.change_mission("local", role, wait, commit=False)
            assert game.change_mission("local", role, wait, commit=True) is None
            now = 102
            with world.transaction(write=True) as session:
                completed, active = mission_timers(session, role, now)
                assert completed == () and active == [(wait.mission_id, 103)]
            assert game.change_mission("local", role, survey, commit=False) is None

    with start_world() as world:
        world.clock = lambda: now
        with start_game(world) as game:
            first, wait, survey, collect, report, final = game.missions.values()
            room = game.scenes[972001]
            with world.transaction(write=True) as session:
                assert mission_timers(session, role, now) == ((), [(wait.mission_id, 103)])
                now = 103
                assert mission_timers(session, role, now) == ((wait.mission_id,), [])
            turn_in(game, wait)
            assert game.change_mission("local", role, survey, commit=False)
            assert not game.save_position("local", role, (1, 0, 0), scene=room, mission_progress=True).missions
            assert game.change_mission("local", role, survey, commit=True) is None
            assert game.save_position("local", role, (1.5, 0, 0), scene=room, mission_progress=True).missions == (
                survey.mission_id,
            )
            game.save_position("local", role, (2, 0, 0), scene=room, mission_progress=True)
            turn_in(game, survey)
            assert game.attack("local", role, room, 972601, 972113) is None
            assert game.change_mission("local", role, collect, commit=False)
            assert game.attack("local", role, room, 972601, 972113) is not None
            with world.transaction() as session:
                assert mission_stage(session, role, collect.mission_id) == ACCEPTED
                assert (collect.mission_id, ACCEPTED, 1) in snapshot(session, role).fetchall()
            assert game.change_mission("local", role, collect, commit=True) is None
            now = 104
            assert game.attack("local", role, room, 972601, 972114) is not None
            with world.transaction() as session:
                assert (collect.mission_id, COMPLETED, 2) in snapshot(session, role).fetchall()
            turn_in(game, collect)
            assert game.change_mission("local", role, report, commit=False)
            assert game.save_position("local", role, (0.5, 0, 0), scene=room, mission_progress=True).missions == (
                report.mission_id,
            )
            game.save_position("local", role, room.spawn, scene=room, mission_progress=True)
            turn_in(game, report)
            assert game.change_mission("local", role, final, commit=False)
            turn_in(game, final)

    with start_world() as world:
        world.clock = lambda: now
        with start_game(world) as game:
            assert game.role("local", role)["experience"] == 40
            for mission in game.missions.values():
                assert game.change_mission("local", role, mission, commit=False) is None
                assert game.change_mission("local", role, mission, commit=True) is None
            with world.transaction() as session:
                assert all(mission_stage(session, role, key) == TURNED_IN for key in game.missions)
                assert (
                    wallet_balance(session, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN])
                    == starting_silver + 28
                )
                assert sorted((stack.item_id, stack.quantity) for stack in load_bag(session, role).values()) == [
                    (972301, 2),
                    (972302, 1),
                ]


@pytest.mark.parametrize(
    ("variant", "shortage"),
    [
        ("complete", False),
        ("one_target", True),
        ("later_gate", True),
        ("shared_target", True),
        ("two_per_defeat", False),
        ("additional_line", False),
        ("separate_exit", False),
    ],
)
def test_original_quest_world_requires_enough_fixed_defeat_sources(quest_profiles, variant, shortage):
    """Report only a proved shortage of defeats in an ordinary fixed scene.

    Args:
        quest_profiles: Published example inputs.
        variant: Change one local target, objective or scene configuration.
        shortage: Whether the ordinary scene cannot supply the required loot.
    """
    profiles, mask = quest_profiles
    files = ConfigFiles.load(profiles)
    _, args = parse_options(
        ["--game-send-mask-file", str(mask)],
        database=":memory:",
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=True,
        scenario=resolve_scenario(files),
    )
    primary, options = game_options(args)
    combat = options["combat"]
    if variant in {"one_target", "two_per_defeat", "additional_line", "separate_exit"}:
        combat["targets"] = combat["targets"][:1]
    if variant == "later_gate":
        combat["targets"][1]["requires_mission"] = 7525
    elif variant == "shared_target":
        combat["targets"][1].pop("requires_mission")
        combat["targets"][1]["shared_respawn_ms"] = 1000
    elif variant == "two_per_defeat":
        next(quest for quest in options["quest"] if quest["mission_id"] == 7524)["action"]["loot"]["per_defeat"] = 2
    elif variant in {"additional_line", "separate_exit"}:
        (room,) = options["extra_scenes"]
        change = {"extra_lines": 1} if variant == "additional_line" else {"exit_to": primary.class_id}
        options["extra_scenes"] = (replace(room, **change),)
    gaps = acceptance_gaps(
        primary, options, economy=files.model.economy, loot=files.model.loot, require_trade_catalogs=True
    )
    count_gaps = [gap for gap in gaps if "mission 7524" in gap and "loot units" in gap]
    assert count_gaps == (
        ["--game-combat: mission 7524 can supply at most 1 of 2 loot units from private defeats in scene 972001"]
        if shortage
        else []
    )


@pytest.mark.parametrize("change", ["reach", "removed"])
def test_profile_change_does_not_complete_an_old_timer(quest_profiles, tmp_path, change):
    """Only current countdown objectives may advance on the saved timer.

    Args:
        quest_profiles: Published example inputs.
        tmp_path: Isolated editable profile and persistent database.
        change: Replace the timed objective or temporarily omit its mission.
    """
    profiles, mask = quest_profiles
    trade, source = profiles
    editable = tmp_path / "edited.toml"
    original = (
        source.read_text()
        + """

[[scenario.profiles.quest]]
mission_id = 7527
scene_class = 972001
prerequisite_id = {json_null = true}
npc = {data_id = 972101, position = [0, 0, 0], radius = 1}
action = {countdown_seconds = 5}
"""
    )
    editable.write_text(original)
    path = tmp_path / "timers.db"
    now = 100

    @contextmanager
    def serve():
        """Resolve the current TOML and reopen the same local world."""
        files = ConfigFiles.load([trade, editable])
        _, args = parse_options(
            ["--game-send-mask-file", str(mask)],
            database=path,
            api_port=0,
            game_port=0,
            allow_registration=False,
            require_game=True,
            scenario=resolve_scenario(files),
        )
        primary, options = game_options(args)
        with LocalWorldServer(path, port=0, settings=files.model, accounts={"local": "x" * 32}) as world:
            world.clock = lambda: now
            with GlobalGameServer(world, 0, primary, **options) as game:
                yield world, game

    def sync_timers(game):
        """Reconcile the current mission timers through the in-process handler.

        Args:
            game: Server holding the current authored mission profiles.
        """
        handler = object.__new__(GameHandler)
        handler.server, handler.scene, handler.role_id = game, game.scenes[972001], role
        completed = []
        handler.reply = lambda *_: None
        handler.publish_completed_mission = completed.append
        handler.sync_missions()
        return completed, handler.next_mission_deadline

    with serve() as (world, game):
        role = game.create_role("local", "Surveyor", {2: 0, 3: 1}, [])["id"]
        assert game.change_mission("local", role, game.missions[7521], commit=True) is not None
        assert game.change_mission("local", role, game.missions[7522], commit=False)
        assert game.change_mission("local", role, game.missions[7527], commit=False)
        assert sync_timers(game) == ([], 103)

    doc = tomlkit.parse(original)
    quests = doc["scenario"]["profiles"]["quest"]
    if change == "reach":
        quests[1]["action"] = {"position": [1.5, 0, 0], "radius": 0.25, "requires_interaction": False}
    else:
        del quests[1]
        quests[1]["prerequisite_id"] = 7521
    editable.write_text(doc.as_string())

    now = 102
    with serve() as (world, game):
        before_deadline = sync_timers(game)
        now = 104
        after_old_deadline = sync_timers(game)
        now = 105
        after_current_deadline = sync_timers(game)
        assert (before_deadline, after_old_deadline, after_current_deadline) == (
            ([], 105),
            ([], 105),
            ([7527], None),
        )
        assert sync_timers(game) == ([], None)
        with world.transaction() as session:
            stored = (
                session.connection()
                .exec_driver_sql(
                    "SELECT stage, timer_deadline FROM global_missions WHERE character_id=? AND mission_id=?",
                    (role, 7522),
                )
                .fetchone()
            )
            assert tuple(stored) == (ACCEPTED, 103)
            assert mission_stage(session, role, 7527) == COMPLETED
        if change == "reach":
            mission = game.missions[7522]
            assert game.change_mission("local", role, mission, commit=True) is None
            room = game.scenes[972001]
            assert game.save_position("local", role, (1.5, 0, 0), scene=room, mission_progress=True).missions == (7522,)
            assert game.change_mission("local", role, mission, commit=True) is not None
            assert game.change_mission("local", role, mission, commit=True) is None

    editable.write_text(original)
    with serve() as (world, game):
        if change == "removed":
            assert sync_timers(game) == ([7522], None)
            assert game.change_mission("local", role, game.missions[7522], commit=True) is not None
        assert sync_timers(game) == ([], None)
        assert game.change_mission("local", role, game.missions[7522], commit=True) is None
        assert game.role("local", role)["experience"] == 9
        with world.transaction() as session:
            assert mission_stage(session, role, 7522) == TURNED_IN
