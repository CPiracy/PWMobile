"""Validate opt-in virtual Gold Ingot exchange rates through both launch formats."""

from pathlib import Path

import pytest
from pydantic import ValidationError
from test_scenario_launch import configured_options

from pwm.config.documents import ConfigFiles
from pwm.config.progress import CurrencyExchange
from pwm.config.world import game_options
from pwm.game.global_currency_exchange import parse_profile
from pwm.game.global_shop import GOLD_COIN, MAX_BALANCE, SILVER_COIN, SILVER_INGOTS, YUANBAO


@pytest.mark.parametrize(
    ("config", "targets"),
    [
        ({"rate": 7, "fee": 2}, {SILVER_COIN}),
        ({"rate": 7, "fee": 2, "allow_gold_ingots": True}, {SILVER_COIN}),
        ({"rate": 7, "fee": 2, "allow_gold_ingots": True, "gold_coins_per_gold_ingot": 600}, {SILVER_COIN, GOLD_COIN}),
        (
            {"rate": 7, "fee": 2, "allow_gold_ingots": True, "silver_ingots_per_gold_ingot": 10},
            {SILVER_COIN, SILVER_INGOTS},
        ),
    ],
)
def test_opt_in_exchange_targets_survive_toml_and_legacy_loader(tmp_path, config, targets):
    """Keep old profiles and enable each optional target independently through TOML.

    Args:
        tmp_path: Temporary configuration path.
        config: Authored virtual conversion terms.
        targets: Expected supported target currencies.
    """
    from pwm.config.models import Settings

    (tmp_path / "mask.bin").write_bytes(b"synthetic")
    path = tmp_path / "exchange.toml"
    settings = Settings.model_validate(
        {
            "server": {"game_port": 0},
            "scenario": {
                "inputs": {"send_mask_file": "mask.bin"},
                "profiles": {"scene": {"class_id": 11, "spawn": [1, 2, 3]}, "currency_exchange": config},
            },
        }
    )
    ConfigFiles.create(path, settings)
    files = ConfigFiles.load([path])
    _, options = game_options(configured_options(files))
    assert options["currency_exchange"] == config
    assert parse_profile(options["currency_exchange"]).targets == targets
    assert parse_profile(config) == parse_profile(options["currency_exchange"])


@pytest.mark.parametrize("field", ["gold_coins_per_gold_ingot", "silver_ingots_per_gold_ingot"])
@pytest.mark.parametrize(
    ("allow", "rate"), [(None, 1), (False, 1), (True, 0), (True, -1), (True, True), (True, MAX_BALANCE + 1)]
)
def test_invalid_target_rates_are_rejected(field, allow, rate):
    """Reject non-positive, oversized or unapproved virtual rates in both profile formats.

    Args:
        field: Optional target rate field.
        allow: Explicit permission to spend Gold Ingots, when present.
        rate: Invalid or unapproved rate.
    """
    config = {"rate": 7, "fee": 2, field: rate}
    if allow is not None:
        config["allow_gold_ingots"] = allow
    with pytest.raises(ValidationError):
        CurrencyExchange.model_validate(config)
    with pytest.raises(ValueError):
        parse_profile(config)


def test_acceptance_example_has_five_virtual_routes_without_checkout():
    """Match the displayed conversion amounts in the isolated local acceptance example."""
    path = Path(__file__).resolve().parents[2] / "config/examples/acceptance.toml"
    settings = ConfigFiles.load([path]).model
    scenario = settings.scenario
    terms = scenario.profiles.currency_exchange.model_dump(exclude_none=True)
    profile = parse_profile(terms, silver_per_ingot=settings.economy.silver_per_ingot)
    assert profile.rates == {
        (GOLD_COIN, SILVER_COIN): (10, 0),
        (SILVER_INGOTS, SILVER_COIN): (600, 0),
        (YUANBAO, SILVER_COIN): (6000, 0),
        (YUANBAO, GOLD_COIN): (600, 0),
        (YUANBAO, SILVER_INGOTS): (10, 0),
    }
    assert not scenario.recharge_catalog
    assert scenario.profiles.test_recharges is None
