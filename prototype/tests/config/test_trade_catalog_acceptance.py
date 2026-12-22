"""Check the optional trade coverage gate without requiring active sales."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from trade_examples import complete_catalogues
from typer.testing import CliRunner

from pwm import cli, runtime
from pwm.game.global_game import Scene, SceneNpc

SCENE = Scene(11, (0, 0, 0), npcs=(SceneNpc(1, 3, (0, 0, 0), 1, 2),))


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


def test_virtual_trade_example_passes_without_opening_world(monkeypatch, tmp_path):
    """Load the checked-in synthetic profile through the normal CLI.

    Args:
        monkeypatch: Prevent opening the world during a read-only check.
        tmp_path: Directory for the generated fixture and prospective database.
    """
    profile = Path(__file__).parents[2] / "config/examples/virtual-trade-test.toml"
    mask = tmp_path / "fixture.bin"
    mask.write_bytes(b"synthetic")
    database = tmp_path / "world.sqlite3"
    world = Mock(side_effect=AssertionError("listener opened"))
    monkeypatch.setattr(runtime, "LocalWorldServer", world)
    result = CliRunner().invoke(
        cli.app,
        [
            "--config",
            str(profile),
            "--database",
            str(database),
            "--check-trade-catalogs",
            "--",
            "--game-send-mask-file",
            str(mask),
        ],
    )
    assert result.exit_code == 0, result.output
    assert not world.called and not database.exists()
    (report,) = [json.loads(line) for line in result.output.splitlines() if '"event": "trade_catalog_coverage"' in line]
    assert report["gaps"] == []
    assert report["checkout"] == {"catalog": False, "test_orders": False}
    assert report["catalogs"]["system_market"]["pages_by_category"] == {"stocked": 2, "empty": 0}
    assert report["catalogs"]["limit_shop"]["state"] == "disabled"
    assert report["catalogs"]["token_shop"]["state"] == "disabled"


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


@pytest.mark.parametrize("size", [1, 2, 3])
def test_market_pages_match_both_preflight_reports(capsys, size):
    """Distinguish empty categories and partial last pages before launching the client.

    Args:
        capsys: Capture the independent and full profile checks.
        size: Configured items per page.
    """
    from pwm.config.acceptance import acceptance_gaps
    from pwm.config.trade_acceptance import trade_catalog_gaps

    profiles = complete_catalogues()
    profiles["system_market"] = {"page_size": size, "categories": {"a": [9, 2000, 2033], "empty": []}}
    assert not trade_catalog_gaps(SCENE, profiles)
    acceptance_gaps(SCENE, profiles)
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    trade = next(row["catalogs"]["system_market"] for row in events if row["event"] == "trade_catalog_coverage")
    full = next(row for row in events if row["event"] == "acceptance_system_market")
    for report in (trade, full):
        assert report["page_size"] == size
        assert report["pages_by_category"] == {"a": {1: 3, 2: 2, 3: 1}[size], "empty": 0}
        assert report["items_by_category"] == {"a": 3, "empty": 0}


@pytest.mark.parametrize(
    ("enabled", "now", "expected"),
    [
        (False, 150000, {}),
        (True, 99999, {}),
        (True, 100000, {"0": 1}),
        (True, 150000, {"0": 1, "1": 1}),
        (True, 200000, {"3": 1}),
        (True, 210000, {}),
    ],
)
def test_trade_and_world_checks_distinguish_scheduled_storefronts(enabled, now, expected, capsys, monkeypatch):
    """Report each storefront even when two types share a schedule boundary.

    Args:
        enabled: Operator switch for the whole sale.
        now: Fixed world time in seconds.
        expected: Active item counts grouped by storefront.
        capsys: Captured profile reports.
        monkeypatch: Temporary world clock.
    """
    from pwm.config.acceptance import acceptance_gaps
    from pwm.config.trade_acceptance import trade_catalog_gaps

    monkeypatch.setattr("time.time", lambda: now)
    profiles = complete_catalogues()
    limits = profiles["limit_shop"]
    limits["enabled"] = enabled
    limits["offers"]["1"]["starts_at"] = 150000
    limits["offers"]["3"].update(starts_at=200000, expires_at=210000)
    assert not trade_catalog_gaps(SCENE, profiles, now=now)
    acceptance_gaps(SCENE, profiles)
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    trade = next(row["catalogs"]["limit_shop"] for row in events if row["event"] == "trade_catalog_coverage")
    full = next(row for row in events if row["event"] == "acceptance_limit_shop")
    assert trade["offers_by_type"] == {"0": 1, "1": 1, "3": 1}
    for report in (trade, full):
        assert report["active_by_type"] == expected
        assert report["active_offer_count"] == sum(expected.values())
        assert report["state"] == ("configured" if enabled else "disabled")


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


def test_world_gate_checks_virtual_subcatalogues_even_when_stores_are_paused():
    """Require all authored storefronts only when checking the full world."""
    from pwm.config.acceptance import acceptance_gaps

    profiles = complete_catalogues()
    del profiles["exchange"]["offers"]["102"]
    del profiles["limit_shop"]["offers"]["3"]
    del profiles["common_limit_shop"]["offers"]["3"]
    del profiles["token_shop"]
    missing = {
        "exchange: missing offer IDs [102]",
        "limit_shop: missing shop types [3]",
        "common_limit_shop: missing shop types [2]",
        "token_shop: missing catalogue",
    }
    assert not missing.intersection(acceptance_gaps(SCENE, profiles))
    assert missing <= set(acceptance_gaps(SCENE, profiles, require_trade_catalogs=True))
    assert not missing.intersection(acceptance_gaps(SCENE, complete_catalogues(), require_trade_catalogs=True))
