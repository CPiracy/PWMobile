"""Exercise profession-selected mission grants in the ordinary reward transaction."""

from contextlib import closing
from functools import partial

import pytest
import test_global_game as fixture

from pwm.config.documents import ConfigFiles
from pwm.config.quests import Quest
from pwm.db import errors as storage_errors
from pwm.game.global_game import GlobalGameServer, Scene
from pwm.game.global_inventory import consume_item_stack, load_bag, parse_bag
from pwm.game.global_missions import COMPLETED, TURNED_IN, mission_stage, parse_missions, validate_mission_rewards
from pwm.game.global_shop import SILVER_COIN, wallet_balance

MISSION = 8121
FIRST = 820211
SECOND = 820212
MATERIAL = 820213
FILLER = 820214
STATS = {f"{profession}:0": fixture.LAB_STARTING_STATS["1:0"] for profession in (0, 1, 2)}
QUEST = fixture.LAB_QUEST | {
    "mission_id": MISSION,
    "action": {"complete_on_accept": True},
    "items": [{"item_id": MATERIAL, "quantity": 1}],
    "profession_items": {"0": FIRST, "1": SECOND},
    "silver": 11,
}
BAG = {"slots": 2, "items": {str(item): {"max_stack": 1, "bound": True} for item in (FIRST, SECOND, MATERIAL, FILLER)}}


def harness(tmp_path):
    """Prepare an isolated game fixture.

    Args:
        tmp_path: Directory for the temporary database.

    Returns:
        The fixture's listener factory and shared database path.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "profession-reward.sqlite3"
    return partial(case.serve, Scene(41, (0, 0, 0)), starting_stats=STATS)


def state(web, game, role):
    """Inspect all state changed by a completed mission.

    Args:
        web: The local HTTP listener.
        game: The game listener using the same database.
        role: The stored character ID.

    Returns:
        Stored character data, stage, silver and backpack stacks.
    """
    with web.transaction() as database:
        return (
            game.role("local", role),
            mission_stage(database, role, MISSION),
            wallet_balance(database, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN]),
            load_bag(database, role),
        )


def accepted(game, profession):
    """Create one synthetic role and accept the ordinary mission.

    Args:
        game: Listener with the configured reward mission.
        profession: Stored character profession.

    Returns:
        The new character ID.
    """
    role = game.create_role("local", f"Training{profession}", {2: 0, 3: profession}, ())["id"]
    assert game.change_mission("local", role, game.missions[MISSION], commit=False)
    return role


def test_each_profession_receives_only_its_item_and_shared_rewards(tmp_path):
    """Grant variants separately, reject an unmapped role and retain completed rewards after restart."""
    start = harness(tmp_path)
    roles = {}
    saved = {}
    with start(quest=QUEST, bag=BAG) as (web, game):
        mission = game.missions[MISSION]
        for profession, weapon in ((0, FIRST), (1, SECOND), (2, None)):
            role = roles[profession] = accepted(game, profession)
            before = state(web, game, role)
            assert before[1] == COMPLETED
            result = game.change_mission("local", role, mission, commit=True)
            after = saved[profession] = state(web, game, role)
            if weapon is None:
                assert result is None
                assert after == before
                continue
            assert result is not None
            assert after[1] == TURNED_IN
            assert after[0]["experience"] == before[0]["experience"] + 7
            assert after[2] == before[2] + 11
            assert {(stack.item_id, stack.quantity) for stack in after[3].values()} == {(weapon, 1), (MATERIAL, 1)}
    with start(quest=QUEST, bag=BAG) as (web, game):
        for profession, role in roles.items():
            assert state(web, game, role) == saved[profession]
            assert game.change_mission("local", role, game.missions[MISSION], commit=True) is None
            assert state(web, game, role) == saved[profession]


def test_full_backpack_rolls_back_fixed_and_profession_grants(tmp_path):
    """Keep the original completed mission and balance if a conditional item cannot fit."""
    with harness(tmp_path)(quest=QUEST, bag=BAG) as (web, game):
        role = accepted(game, 1)
        assert game.grant_item("local", role, FILLER, 1)
        before = state(web, game, role)
        mission = game.missions[MISSION]
        assert game.change_mission("local", role, mission, commit=True) is None
        assert state(web, game, role) == before
        with web.transaction(write=True) as database:
            ((slot, stack),) = before[3].items()
            consume_item_stack(database, role, slot, stack, 1)
        assert game.change_mission("local", role, mission, commit=True) is not None
        saved = state(web, game, role)
        assert saved[1] == TURNED_IN
        assert saved[2] == before[2] + 11
        assert {stack.item_id for stack in saved[3].values()} == {MATERIAL, SECOND}


def test_storage_failure_of_profession_item_rolls_back_transaction(tmp_path):
    """Undo fixed item and mission state when the selected item's insert is denied."""
    with harness(tmp_path)(quest=QUEST, bag=BAG) as (web, game):
        role = accepted(game, 1)
        before = state(web, game, role)
        with closing(web.connect()) as database, database:
            database.execute(
                f"CREATE TRIGGER skip_selected_reward BEFORE INSERT ON global_bag WHEN NEW.item_id={SECOND} "
                "BEGIN SELECT RAISE(FAIL, 'test item write failure'); END"
            )
        with pytest.raises(storage_errors.Error):
            game.change_mission("local", role, game.missions[MISSION], commit=True)
        assert state(web, game, role) == before
        with closing(web.connect()) as database, database:
            database.execute("DROP TRIGGER skip_selected_reward")
        assert game.change_mission("local", role, game.missions[MISSION], commit=True) is not None
        assert state(web, game, role)[1] == TURNED_IN


def test_profession_only_reward_uses_configured_mail_delivery(tmp_path):
    """Initialize reward delivery even when the profile has no fixed attachments."""
    path = tmp_path / "policy.toml"
    path.write_text('economy.delivery.reward = "mail"')
    settings = ConfigFiles.load([path]).model

    def configured(world, *args, **kwargs):
        """Apply the loaded delivery policy before initializing the game listener.

        Args:
            world: World whose economy settings control reward delivery.
            *args: Game listener constructor arguments.
            **kwargs: Game listener constructor configuration.

        Returns:
            The listener configured for the requested reward channel.
        """
        world.settings = settings
        return GlobalGameServer(world, *args, **kwargs)

    with harness(tmp_path)(quest=QUEST | {"items": []}, bag=BAG, game_factory=configured) as (web, game):
        role = accepted(game, 0)
        assert game.change_mission("local", role, game.missions[MISSION], commit=True) is not None
        with closing(web.connect()) as database:
            assert [tuple(row) for row in database.execute("SELECT item_id, quantity FROM global_mail")] == [(FIRST, 1)]
        assert state(web, game, role)[3] == {}


@pytest.mark.parametrize(
    "selection",
    ({}, {"00": FIRST}, {"-1": FIRST}, {"2147483648": FIRST}, {0: FIRST}, {"0": True}, {"0": 0}, {"0": "7"}),
)
def test_profile_rejects_invalid_profession_items(selection):
    """Reject missing, malformed and out-of-range reward selections at both profile boundaries."""
    quest = QUEST | {"profession_items": selection}
    with pytest.raises(ValueError):
        Quest.model_validate(quest)
    with pytest.raises(ValueError):
        parse_missions(quest)


def test_reward_capacity_validates_each_variant_separately():
    """Require each possible grant to fit the ordinary backpack without summing alternatives."""
    assert Quest.model_validate(QUEST).profession_items == QUEST["profession_items"]
    missions = parse_missions(QUEST)
    validate_mission_rewards(missions, parse_bag(BAG))
    with pytest.raises(ValueError, match="backpack slots"):
        validate_mission_rewards(missions, parse_bag(BAG | {"slots": 1}))
    missing = dict(BAG["items"])
    del missing[str(SECOND)]
    with pytest.raises(ValueError, match=str(SECOND)):
        validate_mission_rewards(missions, parse_bag(BAG | {"items": missing}))
