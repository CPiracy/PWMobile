"""Verify daily supply deliveries on a live guild base and persistent bag."""

from dataclasses import replace
from functools import partial
from unittest.mock import patch

import pytest
import test_global_game as fixture
from test_guild_commissions import BASE, ENTER_BASE, commission_profiles, enter, send
from test_lucky_star_skill import BAG, CRAFT

from pwm.config.models import Game, Settings
from pwm.db import craft, guild
from pwm.game.global_game import ENTER_SCENE_OK, GlobalGameServer
from pwm.game.global_inventory import add_items, load_bag
from pwm.game.global_world_time import DAY_SECONDS
from pwm.protocol.catalog import command_type
from pwm.protocol.global_wire import LOGIN_RESULT

INFO, BOARD = 11857, 10045
DELIVER, CHANGED = 11377, 10582
CLAIM, PAID = 11001, 12346
MATERIAL = 7100


def supply_settings():
    """Build a compact supply list with two different daily milestones.

    Returns:
        Settings using a non-default world rollover.
    """
    return Settings(
        game=Game(
            day_start="05:45",
            guild_supplies={
                "npc_id": 20309,
                "radius": 0.8,
                "minimum_level": 1,
                "slots": [
                    {"item_id": MATERIAL, "quantity": 2, "contribution": 3},
                    {"item_id": 6200, "quantity": 1, "contribution": 4},
                ],
                "rewards": [{"delivered": 1, "contribution": 5}, {"delivered": 2, "contribution": 10}],
            },
        )
    )


def serve(case, settings):
    """Configure the existing guild manager, second contact and a funded craft wallet.

    Args:
        case: Loopback world fixture.
        settings: Tested personal delivery policy.

    Returns:
        The fixture's listener context.
    """
    source, (base, room), mission, combat = commission_profiles("fight")
    contact = replace(base.npcs[0], server_id=622, data_id=20309)
    return case.serve(
        source,
        extra_scenes=(replace(base, npcs=(*base.npcs, contact)), room),
        quest=[mission],
        combat=combat,
        settings=settings,
        bag=BAG,
        craft=CRAFT | {"rank_up": CRAFT["rank_up"] | {"starting_contribution": 0}},
        starting_stats=fixture.LAB_STARTING_STATS,
        game_factory=partial(GlobalGameServer, scene_players=True),
    )


def replies(packets, command):
    """Decode only matching server response records.

    Args:
        packets: Frames drained through the next heartbeat.
        command: Numeric response ID.

    Returns:
        Native replies preserving the order of the repeated slot list.
    """
    return [command_type(command).FromString(body) for key, body in packets if key == command]


def test_daily_delivery_consumes_the_selected_stack_once_and_claims_only_unpaid_tiers(tmp_path):
    """Check physical admission, wrong item, replay, two claims and world-day reset."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "supplies.sqlite3"
    now = 5 * DAY_SECONDS + 5 * 3600 + 45 * 60 - 1
    with (
        serve(case, supply_settings()) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        web.clock = lambda: now
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "GuildCourier")
        case.read_scene(client, role)
        send(case, client, ENTER_SCENE_OK, ((1, 1),))
        with web.transaction(write=True) as db:
            guild.enroll_leader(db, "Supply Guild", role, "supply-guild", now)
            assert add_items(db, role, game.bag, MATERIAL, 3)
            assert add_items(db, role, game.bag, 6200, 1)
            stacks = {stack.item_id: stack.guid for stack in load_bag(db, role).values()}
        first = ((1, stacks[MATERIAL]), (2, 1))
        other = ((1, stacks[6200]), (2, 2))
        assert not replies(send(case, client, INFO), BOARD)
        assert not replies(send(case, client, DELIVER, first), CHANGED)
        enter(case, client, ENTER_BASE, BASE)
        (initial,) = replies(send(case, client, INFO), BOARD)
        assert [(s.f1, s.f2, s.f3, s.f4) for s in initial.f1] == [(1, MATERIAL, 0, 2), (2, 6200, 0, 1)]
        assert initial.f4 and initial.f3 == 0 and list(initial.f7) == [3, 4]
        assert not replies(send(case, client, CLAIM), PAID)
        for invalid in (((1, stacks[6200]), (2, 1)), ((1, stacks[MATERIAL]), (2, 0)), (*first, (2, 1))):
            assert not replies(send(case, client, DELIVER, invalid), CHANGED)
        with patch("pwm.db.guild_supplies.advance", return_value=None):
            assert not replies(send(case, client, DELIVER, first), CHANGED)
        with web.transaction() as db:
            assert craft.contribution_balance(db, role, 0) == 0
            assert {s.guid: s.quantity for s in load_bag(db, role).values()} == {stacks[MATERIAL]: 3, stacks[6200]: 1}
        (change,) = replies(send(case, client, DELIVER, first), CHANGED)
        assert change.f1.f1 == 1 and change.f1.f3 == 2
        assert not replies(send(case, client, DELIVER, first), CHANGED)
        assert [p.f1 for p in replies(send(case, client, CLAIM), PAID)] == [1]
        assert not replies(send(case, client, CLAIM), PAID)
        assert replies(send(case, client, DELIVER, other), CHANGED)
        assert [p.f1 for p in replies(send(case, client, CLAIM), PAID)] == [2]
        assert not replies(send(case, client, CLAIM), PAID)
        with web.transaction() as db:
            assert craft.contribution_balance(db, role, 0) == 22
            assert [(s.guid, s.quantity) for s in load_bag(db, role).values()] == [(stacks[MATERIAL], 1)]
        now += 1
        (reset,) = replies(send(case, client, INFO), BOARD)
        assert reset.f3 == 0 and [s.f3 for s in reset.f1] == [0, 0]
        assert not replies(send(case, client, CLAIM), PAID)
        assert not replies(send(case, client, DELIVER, first), CHANGED)
        with web.transaction() as db:
            assert craft.contribution_balance(db, role, 0) == 22
            assert [s.quantity for s in load_bag(db, role).values()] == [1]


@pytest.mark.parametrize("problem", ["contact", "missing", "duplicate", "last", "overflow"])
def test_delivery_rejects_an_unusable_board_before_serving(tmp_path, problem):
    """Ensure malformed daily supplies cannot start a listener."""
    config = supply_settings().game.guild_supplies.model_dump()
    if problem == "contact":
        config["npc_id"] = 9999
    elif problem == "missing":
        config["slots"][0]["item_id"] = 9999
    elif problem == "duplicate":
        config["rewards"][0]["delivered"] = 2
    elif problem == "last":
        config["rewards"].pop()
    elif problem == "overflow":
        config["slots"][0]["quantity"] = 10_000
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "invalid.sqlite3"
    with pytest.raises(ValueError), serve(case, Settings(game=Game(guild_supplies=config))):
        pytest.fail("Unusable supply profile was served")
