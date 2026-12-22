"""Preserve a previously claimed synthetic weekly reward after disabling checkout."""

from contextlib import contextmanager
from pathlib import Path

import pytest
from listeners import running_listeners
from test_local_world import request
from test_scenario_launch import configured_options

from pwm.api.local_world import LocalWorldServer
from pwm.config.documents import ConfigFiles
from pwm.config.trade_acceptance import trade_catalog_gaps
from pwm.config.world import game_options
from pwm.game import lab_test_recharges
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import load_bag
from pwm.game.global_shop import BOUND_INGOTS, wallet_balance
from pwm.game.local_rules import RuleError


@pytest.mark.parametrize("later_week", [False, True])
def test_weekly_claim_survives_disabled_checkout(tmp_path, monkeypatch, later_week):
    """Keep the old claim, items and virtual storefront after retiring the laboratory bonus.

    Args:
        tmp_path: Isolated world database and synthetic input directory.
        monkeypatch: Supply only the selected tab at the existing request decoder boundary.
        later_week: Reopen during the next quota week instead of the original week.
    """
    profile = Path(__file__).parents[2] / "config/examples/virtual-trade-test.toml"
    mask = tmp_path / "fixture.bin"
    mask.write_bytes(b"synthetic")
    account = "local"
    key = "weekly-transition-synthetic-access-key"
    tab, item, amount = 7, 9101, 17
    now = 1_767_571_210
    week = lab_test_recharges.week_start(now)
    next_week = lab_test_recharges.week_start(now + 7 * 86400)
    weekly_checkout = {
        "products": {"paper-pack": amount},
        "weekly_bonus": {"tab_id": tab, "total_charge": amount, "week_charge": amount, "item_id": item, "quantity": 2},
    }
    monkeypatch.setattr(lab_test_recharges, "only_argument", lambda *_: tab)

    @contextmanager
    def serve(enabled):
        """Open the same database with or without the laboratory checkout.

        Args:
            enabled: Whether to add the explicitly authored test bonus.

        Yields:
            The loopback HTTP world and the configured game server.
        """
        scene, options = game_options(
            configured_options(ConfigFiles.load([profile]), ("--game-send-mask-file", str(mask)))
        )
        if enabled:
            options["test_recharges"] = weekly_checkout
        else:
            assert not trade_catalog_gaps(scene, options)
        with LocalWorldServer(tmp_path / "world.sqlite3", port=0, accounts={account: key}) as world:
            world.clock = lambda: now + (7 * 86400 if not enabled and later_week else 0)
            with GlobalGameServer(world, 0, scene, **options) as game:
                world.game = game
                with running_listeners(world):
                    yield world, game

    with serve(True) as (world, game):
        status, response = request(world.server_port, "POST", "/session", key)
        assert status == 201
        token = response["token"]
        role = game.create_role(account, "Weekly Transition", {2: 0, 3: 1}, ())["id"]
        route = f"/characters/{role}/wallet/test-recharges"
        order = {"order_id": "weekly-paper"}
        assert (
            request(world.server_port, "POST", route, token, order | {"action": "start", "product": "paper-pack"})[0]
            == 200
        )
        assert request(world.server_port, "POST", route, token, order | {"action": "confirm"})[0] == 200
        with world.transaction(write=True) as database:
            slots, snapshot = lab_test_recharges.claim_weekly_bonus(
                database, account, role, week, game.weekly_recharge, game.bag, b"", decoded=object()
            )
            assert snapshot == (tab, amount, amount)
            saved_bag = load_bag(database, role)
            assert saved_bag == slots
            assert [(stack.item_id, stack.quantity) for stack in slots.values()] == [(item, 2)]
            saved_wallet = wallet_balance(database, role, BOUND_INGOTS, game.wallet_defaults[BOUND_INGOTS])

    with serve(False) as (world, game):
        assert game.test_recharges is None and game.weekly_recharge is None and not game.recharge_catalog
        with pytest.raises(RuleError, match="test_recharge_disabled") as error:
            with world.transaction(write=True) as database:
                lab_test_recharges.claim_weekly_bonus(
                    database,
                    account,
                    role,
                    lab_test_recharges.week_start(world.clock()),
                    game.weekly_recharge,
                    game.bag,
                    b"",
                    decoded=object(),
                )
        assert error.value.status == 404
        with world.transaction() as database:
            assert lab_test_recharges.weekly_snapshot(database, account, week) == (tab, amount, amount)
            assert lab_test_recharges.weekly_snapshot(database, account, next_week) == (0, amount, 0)
            assert load_bag(database, role) == saved_bag
            assert wallet_balance(database, role, BOUND_INGOTS, game.wallet_defaults[BOUND_INGOTS]) == saved_wallet
        status, response = request(world.server_port, "POST", "/session", key)
        assert status == 201
        assert request(world.server_port, "GET", "/world/system-market?category=stocked&page=1", response["token"]) == (
            200,
            {"category": "stocked", "page": 1, "page_count": 2, "items": [9101, 9103]},
        )
