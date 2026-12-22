"""Exercise both exclusive branches in the standalone authored TOML world."""

from functools import partial
from pathlib import Path

import pytest

from pwm.api.local_world import LocalWorldServer
from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options
from pwm.db.missions import COMPLETED, TURNED_IN, mission_stage
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import load_bag
from pwm.game.global_shop import SILVER_COIN, wallet_balance


@pytest.mark.parametrize(
    ("selected", "other", "branch_experience", "branch_silver", "branch_item"),
    [(7532, 7533, 5, 4, (973301, 1)), (7533, 7532, 7, 6, (973302, 2))],
)
def test_original_branching_world_persists_only_one_inspection(
    tmp_path, selected, other, branch_experience, branch_silver, branch_item
):
    """Complete either explicit branch, reject the incompatible branch and claim one final reward.

    Args:
        tmp_path: Disposable authoring inputs and persistent test database.
        selected: Chosen inspection mission ID.
        other: Mutually excluded inspection mission ID.
        branch_experience: Distinct experience reward for the chosen inspection.
        branch_silver: Distinct silver reward for the chosen inspection.
        branch_item: Distinct item ID and quantity for the chosen inspection.
    """
    profile = Path(__file__).parents[2] / "config/examples/original-branching-world-test.toml"
    mask = tmp_path / "synthetic.bin"
    mask.write_bytes(b"synthetic")
    database = tmp_path / "branching.db"

    def launch():
        """Reload the same standalone author profile for each server lifetime.

        Returns:
            Factories for the local world and game server.
        """
        files = ConfigFiles.load([profile])
        _, args = parse_options(
            ["--game-send-mask-file", str(mask)],
            database=database,
            api_port=0,
            game_port=0,
            allow_registration=False,
            require_game=True,
            scenario=resolve_scenario(files),
        )
        scene, options = game_options(args)
        open_world = partial(LocalWorldServer, database, port=0, settings=files.model, accounts={"local": "x" * 32})
        open_game = partial(GlobalGameServer, port=0, scene=scene, **options)
        return open_world, open_game

    def claim(game, mission):
        """Turn in a completed mission exactly once.

        Args:
            game: Current local game server.
            mission: Authored mission ID to turn in.
        """
        assert game.change_mission("local", role, game.missions[mission], commit=True) is not None
        assert game.change_mission("local", role, game.missions[mission], commit=True) is None

    def reward_state(world, game):
        """Read the durable mission stages and the exact virtual rewards.

        Args:
            world: Local world holding the saved character state.
            game: Current local game server.

        Returns:
            Mission stages, experience, silver and ordered backpack contents.
        """
        experience = game.role("local", role)["experience"]
        with world.transaction() as session:
            stages = tuple(mission_stage(session, role, key) for key in (7531, selected, other, 7534))
            silver = wallet_balance(session, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN])
            items = sorted((stack.item_id, stack.quantity) for stack in load_bag(session, role).values())
        return stages, experience, silver, items

    open_world, open_game = launch()
    with open_world() as world, open_game(world) as game:
        role = game.create_role("local", "WorkshopInspector", {2: 0, 3: 1}, [])["id"]
        assert game.role("local", role)["scene_class"] == 973001
        assert reward_state(world, game) == ((COMPLETED, None, None, None), 0, 0, [])
        for locked in (selected, other, 7534):
            assert game.change_mission("local", role, game.missions[locked], commit=False) is None
        claim(game, 7531)
        assert game.change_mission("local", role, game.missions[selected], commit=False)
        assert game.change_mission("local", role, game.missions[other], commit=False) is None
        assert game.change_mission("local", role, game.missions[7534], commit=False) is None
        claim(game, selected)
        branch_state = ((TURNED_IN, TURNED_IN, None, None), 3 + branch_experience, 2 + branch_silver, [branch_item])
        assert reward_state(world, game) == branch_state

    open_world, open_game = launch()
    with open_world() as world, open_game(world) as game:
        assert reward_state(world, game) == branch_state
        for unavailable in (7531, selected, other):
            for commit in (False, True):
                assert game.change_mission("local", role, game.missions[unavailable], commit=commit) is None
        assert reward_state(world, game) == branch_state
        assert game.change_mission("local", role, game.missions[7534], commit=False)
        claim(game, 7534)
        final_state = (
            (TURNED_IN, TURNED_IN, None, TURNED_IN),
            14 + branch_experience,
            10 + branch_silver,
            sorted((branch_item, (973303, 1))),
        )
        assert reward_state(world, game) == final_state

    open_world, open_game = launch()
    with open_world() as world, open_game(world) as game:
        for mission in game.missions.values():
            for commit in (False, True):
                assert game.change_mission("local", role, mission, commit=commit) is None
        assert reward_state(world, game) == final_state
