"""Check the optional trade coverage gate without requiring active sales."""

import json
from copy import deepcopy
from unittest.mock import Mock

import pytest
from trade_examples import TRADE
from typer.testing import CliRunner

from pwm import cli, runtime
from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_inventory import BagItem, BagProfile

SCENE = Scene(11, (0, 0, 0), npcs=(SceneNpc(1, 3, (0, 0, 0), 1, 2),))


def complete_catalogues():
    """Build compatible synthetic catalogs with a paused Time Store and expired Mall.

    Returns:
        Resolved game profile options without any required quest or paid checkout.
    """
    profiles = deepcopy(
        {
            key: TRADE[key]
            for key in (
                "shop",
                "mall",
                "exchange",
                "token_shop",
                "common_limit_shop",
                "limit_shop",
                "system_market",
                "market",
            )
        }
    )
    profiles["bag"] = BagProfile(4, {item: BagItem(99, True) for item in (9, 2000, 2033)})
    profiles["currency_exchange"] = {
        "rate": 10,
        "fee": 0,
        "allow_silver_ingots": True,
        "allow_gold_ingots": True,
        "gold_coins_per_gold_ingot": 600,
        "silver_ingots_per_gold_ingot": 10,
    }
    profiles["token_shop"].update(starting_yuanbao=200, enabled=False)
    profiles["market"]["starting_balances"] = {"0": 1000, "2": 200}
    common = profiles["common_limit_shop"]
    common.update(starting_silver=1000, starting_zhenbao_coin=10)
    common["offers"]["3"] = common["offers"]["2"] | {"shop_type": 2, "currency": 20}
    limited = profiles["limit_shop"]
    limited["enabled"] = False
    for kind in (1, 3):
        limited["offers"][str(kind)] = limited["offers"]["0"] | {"shop_type": kind}
    hero = profiles["exchange"]["offers"]["1"]
    for index, item, level in ((8, 2000, 27), (102, 2033, 55)):
        profiles["exchange"]["offers"][str(index)] = hero | {"item_id": item, "min_level": level}
    profiles["mall"]["offers"]["1"].update(sell_end=20260101000000)
    return profiles


@pytest.mark.parametrize("configured", [False, True])
def test_trade_check_is_independent_and_never_opens_world(monkeypatch, tmp_path, configured):
    """Report absent catalogues without requiring quests or opening the database.

    Args:
        monkeypatch: Replace game option loading and reject listener creation.
        tmp_path: Temporary database path.
        configured: Whether all required synthetic catalogues are supplied.
    """
    options = complete_catalogues() if configured else {}
    monkeypatch.setattr(runtime, "world_options", lambda args: {})
    monkeypatch.setattr(runtime, "game_options", Mock(return_value=(SCENE, options)))
    world = Mock(side_effect=AssertionError("listener opened"))
    monkeypatch.setattr(runtime, "LocalWorldServer", world)
    database = tmp_path / "world.sqlite3"
    result = CliRunner().invoke(
        cli.app,
        [
            "--database",
            str(database),
            "--game-port",
            "0",
            "--check-trade-catalogs",
            "--",
            "--game-scene",
            "scene.json",
            "--game-send-mask-file",
            "mask.bin",
        ],
    )
    assert not world.called and not database.exists()
    assert result.exit_code == (0 if configured else 2), result.output
    (report,) = [json.loads(line) for line in result.output.splitlines() if '"event": "trade_catalog_coverage"' in line]
    assert report["catalogs"]["auction"]["state"] == "missing"
    if configured:
        assert report["catalogs"]["limit_shop"]["state"] == "disabled"
        assert report["catalogs"]["limit_shop"]["offer_count"] == 3
        assert report["catalogs"]["token_shop"]["state"] == "disabled"
        assert report["catalogs"]["system_market"]["category_count"] == 2
        assert report["catalogs"]["system_market"]["offer_count"] == 1
        assert not report["gaps"]
    else:
        assert report["catalogs"]["limit_shop"]["state"] == "missing"
        assert len(report["gaps"]) == 9
        assert all("quest" not in gap for gap in report["gaps"])
        assert "auction: missing" not in result.output


def test_trade_coverage_identifies_missing_subcatalogues_and_refuses_paid_checkout(capsys):
    """Report absent exchange offers and shop types even when their parent is configured."""
    from pwm.config.trade_acceptance import trade_catalog_gaps

    profiles = complete_catalogues()
    del profiles["exchange"]["offers"]["102"]
    del profiles["limit_shop"]["offers"]["3"]
    del profiles["common_limit_shop"]["offers"]["3"]
    profiles["currency_exchange"]["allow_silver_ingots"] = False
    profiles["system_market"]["categories"] = {"a": [], "empty": []}
    profiles["recharge_catalog"] = True
    profiles["test_recharges"] = {"products": {"one": 5}}
    gaps = trade_catalog_gaps(SCENE, profiles, now=1_798_000_000)
    assert len(gaps) == 7
    (report,) = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert report["catalogs"]["exchange"]["missing_offers"] == [102]
    assert report["catalogs"]["limit_shop"]["missing_types"] == [3]
    assert report["catalogs"]["common_limit_shop"]["missing_types"] == [2]
    assert report["catalogs"]["currency_exchange"]["missing_pairs"] == [[3, 0]]
    assert report["catalogs"]["system_market"]["state"] == "empty"
    assert report["checkout"] == {"catalog": True, "test_orders": True}


def test_complete_catalogues_need_no_current_sale(capsys):
    """Treat an expired but valid schedule as present catalogue data."""
    from pwm.config.trade_acceptance import trade_catalog_gaps

    profiles = complete_catalogues()
    profiles["limit_shop"]["enabled"] = True
    profiles["token_shop"]["enabled"] = True
    assert trade_catalog_gaps(SCENE, profiles, now=2_000_000_000) == []
    (report,) = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert report["catalogs"]["limit_shop"]["state"] == "configured"
    assert report["catalogs"]["limit_shop"]["active_offer_count"] == 0
    assert report["catalogs"]["mall"]["active_offer_count"] == 0
    assert report["catalogs"]["token_shop"]["schedule_state"] == "expired"


def test_trade_check_reuses_item_validation_and_wallet_consistency():
    """Reject missing item references and incompatible starting balances."""
    from pwm.config.trade_acceptance import trade_catalog_gaps

    profiles = complete_catalogues()
    profiles["mall"]["offers"]["1"]["item_id"] = 900
    with pytest.raises(ValueError, match="Invalid Mall item"):
        trade_catalog_gaps(SCENE, profiles)
    profiles = complete_catalogues()
    profiles["token_shop"]["starting_yuanbao"] += 1
    with pytest.raises(ValueError, match="initial YuanBao balance"):
        trade_catalog_gaps(SCENE, profiles)


def test_optional_and_full_checks_share_missing_currency_and_market_diagnostics(capsys):
    """Keep the original full acceptance scope while using the same trade validation."""
    from pwm.config.acceptance import acceptance_gaps
    from pwm.config.trade_acceptance import trade_catalog_gaps

    profiles = complete_catalogues()
    profiles["market"] = {}
    del profiles["exchange"]["offers"]["102"]
    profiles["currency_exchange"]["allow_silver_ingots"] = False
    full = acceptance_gaps(SCENE, profiles)
    assert "--game-market: supply the authored market profile" in full
    assert not any("missing offer IDs" in gap for gap in full)
    full_events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    (full_exchange,) = [row for row in full_events if row["event"] == "acceptance_currency_exchange"]

    optional = trade_catalog_gaps(SCENE, profiles)
    assert "market: missing catalogue" in optional
    assert "exchange: missing offer IDs [102]" in optional
    (report,) = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert full_exchange["missing_pairs"] == report["catalogs"]["currency_exchange"]["missing_pairs"] == [[3, 0]]
