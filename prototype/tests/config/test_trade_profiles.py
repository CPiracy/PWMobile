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
from pwm.game.system_market import parse_system_market


@pytest.mark.parametrize("percent", [0, 1, 29, 99])
def test_stall_commission_matches_market(percent):
    """Match the original integer rate and keep the independent listing tax unchanged.

    Args:
        percent: Whole percent of proceeds withheld from the seller.
    """
    bag = BagProfile(4, {9: BagItem(99, False)})
    profile = TRADE["market"] | {"listing_tax": 100, "deal_tax": percent}
    legacy = parse_market_lab(Profiles(market=profile).market.model_dump(exclude_none=True), bag)
    del profile["deal_tax"]
    rate = Settings(economy={"stall_commission": percent / 100}).economy.stall_commission
    assert parse_market_lab(profile, bag, stall_commission=rate) == legacy
    assert legacy.catalog.deal_tax == percent


@pytest.mark.parametrize("value", ["-0.01", "0.001", "0.29000000000001", "1.0", "1.01", "true"])
def test_invalid_stall_commission(tmp_path, value):
    """Report the actual source even if the market and rate are in other files.

    Args:
        tmp_path: Temporary document directory.
        value: Invalid TOML literal for the fraction.
    """
    fee = tmp_path / "custom.toml"
    fee.write_text(f"economy.stall_commission = {value}\n")
    world = tmp_path / "world.toml"
    profile = TRADE["market"].copy()
    del profile["deal_tax"]
    ConfigFiles.create(world, Settings(economy={"silver_per_ingot": 5}, scenario={"profiles": {"market": profile}}))
    for paths in ([fee, world], [world, fee]):
        with pytest.raises(ValueError, match=r"custom\.toml.*economy\.stall_commission"):
            ConfigFiles.load(paths)
    with pytest.raises(ValueError, match="stall_commission"):
        parse_market_lab(
            profile, BagProfile(4, {9: BagItem(99, False)}), stall_commission=True if value == "true" else float(value)
        )


def test_invalid_inline_deal_tax(tmp_path):
    """Reject a full seller deduction at the original scenario key.

    Args:
        tmp_path: Directory for independent profile and charge files.
    """
    profile = TRADE["market"].copy()
    del profile["deal_tax"]
    world = tmp_path / "profile.toml"
    ConfigFiles.create(world, Settings(scenario={"profiles": {"market": profile}}))
    fee = tmp_path / "rates.toml"
    fee.write_text("scenario.profiles.market.deal_tax = 100\n")
    with pytest.raises(ValueError, match=r"rates\.toml.*scenario\.profiles\.market\.deal_tax"):
        ConfigFiles.load([world, fee])
    with pytest.raises(ValueError):
        parse_market_lab(profile | {"deal_tax": 100}, BagProfile(4, {9: BagItem(99, False)}))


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
        "system_market": parse_system_market,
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


def test_solo_admission_is_an_exclusive_calendar_objective(tmp_path):
    """Preserve the solo entrance selection in TOML without allowing two progress sources."""
    target = {"activity_id": 11, "scene_class": 123, "points": 8, "limit": 2}
    activity = TRADE["activeness"] | {"solo_admission": target}
    with pytest.raises(ValidationError):
        Profiles.model_validate({"activeness": activity})
    del activity["defeat"]
    path = tmp_path / "calendar.toml"
    ConfigFiles.create(path, Settings(scenario={"profiles": {"activeness": activity}}))
    restored = ConfigFiles.load([path]).model.scenario.profiles.activeness.model_dump(exclude_none=True)
    rule = parse_activeness(restored, BagProfile(4, {9: BagItem(99, False)})).rule
    assert (rule.scene_class, rule.activity_id, rule.points, rule.limit) == (123, 11, 8, 2)


@pytest.mark.parametrize(("scene_id", "vendor_id"), [(11, 3), (11, 4), (12, 3)])
def test_shop_requires_its_vendor_on_the_configured_map(scene_id, vendor_id):
    """Check that the NPC shop is reachable in the resolved acceptance profile."""
    from types import SimpleNamespace

    from pwm.config.acceptance import acceptance_gaps

    vendor = SimpleNamespace(data_id=vendor_id)
    scene = SimpleNamespace(class_id=scene_id, player_data_ids={}, start_professions=(), npcs=[vendor])
    options = {"bag": BagProfile(4, {9: BagItem(99, False)}), "shop": TRADE["shop"]}
    if (scene_id, vendor_id) == (11, 3):
        acceptance_gaps(scene, options)
    else:
        with pytest.raises(ValueError, match="Shop vendor"):
            acceptance_gaps(scene, options)


@pytest.mark.parametrize("enabled", [True, False])
def test_daily_offer_switch_survives_toml_reload(tmp_path, enabled):
    """Retain the prepared sale while controlling whether the server opens it."""
    path = tmp_path / "offers.toml"
    profile = TRADE["limit_shop"] | {"enabled": enabled}
    ConfigFiles.create(path, Settings(scenario={"profiles": {"limit_shop": profile}}))
    saved = ConfigFiles.load([path]).model.scenario.profiles.limit_shop
    data = saved.model_dump(mode="json", exclude_none=True)
    assert data == profile
    shop = parse_limit_shop(data, BagProfile(4, {9: BagItem(99, False)}))
    assert (shop is not None) is enabled
    if enabled:
        assert shop.offers[0].item_id == 9


@pytest.mark.parametrize(
    ("name", "flags"),
    [("mall", {}), ("common_limit_shop", {}), ("limit_shop", {"enabled": True}), ("limit_shop", {"enabled": False})],
)
def test_empty_storefronts_fail_at_the_offer_field(name, flags):
    """Reject missing merchandise before resolving inventory or starting the world.

    Args:
        name: Storefront that requires at least one configured offer.
        flags: Optional availability settings for the catalog.
    """
    catalog = TRADE[name] | flags
    assert getattr(Profiles(**{name: catalog}), name).offers
    with pytest.raises(ValidationError) as error:
        Profiles(**{name: catalog | {"offers": {}}})
    assert any(issue["loc"][-1] == "offers" for issue in error.value.errors())


@pytest.mark.parametrize("change", [{"enabled": 0}, {"enabled": False, "offers": {}}])
def test_disabled_limit_shop_still_validates_its_catalogue(change):
    """Reject invalid switches and empty offer maps before publishing a sale."""
    with pytest.raises(ValueError, match="Limit Shop"):
        parse_limit_shop(TRADE["limit_shop"] | change, BagProfile(4, {9: BagItem(99, False)}))


@pytest.mark.parametrize("enabled, expected", [(None, "missing"), (False, "disabled"), (True, "configured")])
def test_preflight_distinguishes_limit_shop_states(enabled, expected, capsys):
    """Report a disabled catalog separately from a missing profile."""
    import json
    from types import SimpleNamespace

    from pwm.config.acceptance import acceptance_gaps

    scene = SimpleNamespace(class_id=11, player_data_ids={}, start_professions=())
    options = {"bag": BagProfile(4, {9: BagItem(99, False)})}
    if enabled is not None:
        options["limit_shop"] = TRADE["limit_shop"] | {"enabled": enabled}
    acceptance_gaps(scene, options)
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    (status,) = [event for event in events if event["event"] == "acceptance_limit_shop"]
    assert status["state"] == expected
    assert status["offer_count"] == (0 if enabled is None else 1)
    if not enabled:
        assert status["active_by_type"] == {}


@pytest.mark.parametrize(
    "now, expected",
    [(99999, {}), (100000, {"0": 1}), (150000, {"0": 1, "1": 2}), (200000, {"1": 2}), (210000, {})],
)
def test_preflight_separates_active_sale_types(now, expected, capsys, monkeypatch):
    """Report each storefront's scheduled offers at the same instant.

    Args:
        now: Unix time at the schedule boundary.
        expected: Active counts keyed by shop type.
        capsys: Captured server diagnostics.
        monkeypatch: Temporary clock replacement.
    """
    import json
    from types import SimpleNamespace

    from pwm.config.acceptance import acceptance_gaps

    monkeypatch.setattr("time.time", lambda: now)
    scene = SimpleNamespace(class_id=11, player_data_ids={}, start_professions=())
    base = TRADE["limit_shop"]
    ordinary = base["offers"]["0"]
    timed = ordinary | {"shop_type": 1, "starts_at": 150000, "expires_at": 210000}
    profile = base | {"offers": {"0": ordinary, "1": timed, "2": timed | {"show_sort": 3}}}
    acceptance_gaps(scene, {"limit_shop": profile, "bag": BagProfile(4, {9: BagItem(99, False)})})
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    (status,) = [event for event in events if event["event"] == "acceptance_limit_shop"]
    assert status["offer_count"] == 3
    assert status["state"] == "configured"
    assert status["active_by_type"] == expected


@pytest.mark.parametrize(
    ("offset", "enabled", "state"),
    [(-1, True, "upcoming"), (0, True, "active"), (1, True, "active"), (2, True, "expired"), (0, False, "disabled")],
)
def test_token_exchange_preflight_uses_store_hours_and_initial_limits(offset, enabled, state, capsys, monkeypatch):
    """Report the event window and attainable purchase count separately.

    Args:
        offset: Seconds from the inclusive opening time.
        enabled: Operator switch independent of the calendar.
        state: Expected schedule status.
        capsys: Captured server diagnostics.
        monkeypatch: Temporary clock replacement.
    """
    import json
    from types import SimpleNamespace

    from pwm.config.acceptance import acceptance_gaps

    monkeypatch.setattr("time.time", lambda: 1795536000 + offset)
    scene = SimpleNamespace(class_id=11, player_data_ids={}, start_professions=())
    base = TRADE["token_shop"]
    profile = base | {
        "enabled": enabled,
        "start": 20261125000000,
        "end": 20261125000001,
        "min_level": 30,
        "offer": base["offer"] | {"min_level": 45},
    }
    acceptance_gaps(scene, {"token_shop": profile, "bag": BagProfile(4, {9: BagItem(99, False)})})
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    (status,) = [event for event in events if event["event"] == "acceptance_token_shop"]
    assert status["state"] == state
    assert (status["min_level"], status["offer_min_level"]) == (30, 45)
    assert status["initial_budget_units"] == 1
    assert status["count_limit"] == 2
