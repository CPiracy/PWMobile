"""Compare typed trade and reward scenarios with the original game loaders."""

import pytest
from pydantic import ValidationError
from trade_examples import TRADE

from pwm.config.documents import ConfigFiles
from pwm.config.models import Settings
from pwm.config.scenario import Profiles
from pwm.game.global_activeness import parse_activeness
from pwm.game.global_auction import parse_auction
from pwm.game.global_common_limit_shop import parse_common_limit_shop
from pwm.game.global_daily_sign_in import parse_daily_sign_in
from pwm.game.global_exchange import parse_exchange
from pwm.game.global_inventory import BagItem, BagProfile
from pwm.game.global_limit_shop import parse_limit_shop
from pwm.game.global_mall import parse_mall
from pwm.game.global_market_profile import parse_market_lab
from pwm.game.global_new_server_gift import NewServerGift
from pwm.game.global_shop import parse_shop
from pwm.game.global_token_shop import parse_token_shop
from pwm.game.lab_test_recharges import parse_test_recharges


@pytest.mark.parametrize("key", TRADE)
def test_unknown_trade_field(key):
    """Reject typos rather than forwarding unrecognized options to the world."""
    with pytest.raises(ValidationError):
        Profiles.model_validate({key: TRADE[key] | {"unexpected": True}})


def test_trade_loaders(tmp_path):
    """Check all trade inputs after an actual TOML generation and reload."""
    loaders = {
        "shop": parse_shop,
        "mall": parse_mall,
        "exchange": parse_exchange,
        "token_shop": parse_token_shop,
        "common_limit_shop": parse_common_limit_shop,
        "limit_shop": parse_limit_shop,
        "activeness": parse_activeness,
        "new_server_gift": NewServerGift.parse,
        "daily_sign_in_calendar": parse_daily_sign_in,
        "test_recharges": parse_test_recharges,
        "market": parse_market_lab,
        "auction": parse_auction,
    }
    bag = BagProfile(4, {9: BagItem(99, False)})
    target = tmp_path / "offers.toml"
    model = Settings.model_validate({"scenario": {"profiles": TRADE}})
    ConfigFiles.create(target, model)
    loaded = ConfigFiles.load([target]).model.scenario.profiles.model_dump(exclude_none=True)
    assert loaded == TRADE
    for key, parse in loaders.items():
        assert parse(loaded[key], bag) == parse(TRADE[key], bag)
