"""Validate the authored system market independently of personal stalls."""

import pytest
from test_scenario_launch import configured_options

from pwm.api.local_world import LocalWorldServer
from pwm.config.acceptance import acceptance_gaps
from pwm.config.documents import ConfigFiles
from pwm.config.world import game_options
from pwm.game.global_game import GlobalGameServer

PROFILE = """[server]
game_port = 0

[scenario.inputs]
send_mask_file = "mask.bin"

[scenario.profiles.scene]
class_id = 11
spawn = [1, 2, 3]

[scenario.profiles.bag]
slots = 6
items.7 = {max_stack = 10, bound = true}
items.9 = {max_stack = 15, bound = false}
items.12 = {max_stack = 20, bound = false}

[scenario.profiles.system_market]
page_size = 2
categories.empty = []
categories.single = [9]
categories.several = [12, 9, 7]
"""


def test_system_market_reloads_references_and_pages(tmp_path):
    """Load catalogue changes through the normal server configuration.

    Args:
        tmp_path: Temporary configuration and database directory.
    """
    (tmp_path / "mask.bin").write_bytes(b"synthetic")
    path = tmp_path / "market.toml"
    for item_order, pages in (([12, 9, 7], [(12, 9), (7,)]), ([7, 12], [(7, 12)]), ([], [()])):
        path.write_text(PROFILE.replace("[12, 9, 7]", str(item_order)))
        files = ConfigFiles.load([path])
        scene, options = game_options(configured_options(files))
        acceptance_gaps(scene, options)
        with (
            LocalWorldServer(tmp_path / "world.sqlite3", port=0, allow_registration=True) as world,
            GlobalGameServer(world, 0, scene, **options) as game,
        ):
            assert game.market is None
            catalog = game.system_market
            assert tuple(catalog.categories) == ("empty", "single", "several")
            assert catalog.page("empty", 1).items == ()
            assert catalog.page("empty", 1).page_count == 0
            assert catalog.page("single", 1).items == (9,)
            assert catalog.page("single", 1).page_count == 1
            for number, expected in enumerate(pages, 1):
                page = catalog.page("several", number)
                assert page.items == expected
                assert page.page_count == (len(pages) if item_order else 0)
            for category, page in (
                ("empty", 2),
                ("single", 2),
                ("several", 0),
                ("several", True),
                ("several", len(pages) + 1),
                ("absent", 1),
            ):
                with pytest.raises(ValueError):
                    catalog.page(category, page)


def test_system_market_interleaved_requests_and_config_reload():
    """Keep page results independent of previous requests and other catalogue instances."""
    from pwm.game.global_inventory import BagItem, BagProfile
    from pwm.game.system_market import MarketPage, parse_system_market

    bag = BagProfile(1, {item: BagItem(1, False) for item in (101, 102, 103, 104, 105)})
    settings = {
        "page_size": 2,
        "categories": {"stocked": [104, 102, 101, 103, 105], "empty": [], "exact": [103, 101]},
    }
    catalog = parse_system_market(settings, bag)
    expected = MarketPage(3, (105,))
    assert catalog.page("stocked", 3) == expected
    assert catalog.page("empty", 1) == MarketPage(0, ())
    assert catalog.page("stocked", 1) == MarketPage(3, (104, 102))
    assert catalog.page("exact", 1) == MarketPage(1, (103, 101))
    for category, number in (("stocked", 4), ("exact", 2), ("empty", 2), ("stocked", -1)):
        with pytest.raises(ValueError):
            catalog.page(category, number)
    assert catalog.page("stocked", 3) == expected
    assert catalog.page("stocked", 2) == MarketPage(3, (101, 103))

    settings["page_size"] = 3
    settings["categories"]["stocked"][:] = [105, 101, 104, 102]
    reloaded = parse_system_market(settings, bag)
    assert reloaded.page("stocked", 1) == MarketPage(2, (105, 101, 104))
    assert reloaded.page("stocked", 2) == MarketPage(2, (102,))
    assert reloaded.page("empty", 1) == MarketPage(0, ())
    assert catalog.page("stocked", 3) == expected
    assert catalog.page("stocked", 1) == MarketPage(3, (104, 102))


@pytest.mark.parametrize(
    "changes",
    [{"page_size": 0}, {"page_size": True}, {"categories": {"": [7]}}, {"categories": {"a": [True]}}],
)
def test_system_market_rejects_invalid_typed_settings(changes):
    """Require positive sizes and valid category and item references.

    Args:
        changes: Invalid catalogue fields.
    """
    from pwm.config.scenario import Profiles

    data = {"page_size": 2, "categories": {"a": [7]}}
    assert Profiles(system_market=data).system_market is not None
    with pytest.raises(ValueError):
        Profiles(system_market=data | changes)


def test_system_market_rejects_missing_items_before_startup(tmp_path):
    """Reject references that do not resolve in the backpack catalogue.

    Args:
        tmp_path: Isolated market configuration directory.
    """
    (tmp_path / "mask.bin").write_bytes(b"synthetic")
    path = tmp_path / "market.toml"
    path.write_text(PROFILE.replace("[12, 9, 7]", "[99]"))
    scene, options = game_options(configured_options(ConfigFiles.load([path])))
    with pytest.raises(ValueError):
        acceptance_gaps(scene, options)


def test_system_market_rejects_duplicates_in_documents_and_direct_runtime(tmp_path):
    """Apply the same uniqueness requirement to TOML and raw runtime options.

    Args:
        tmp_path: Isolated market configuration directory.
    """
    from pwm.config.trade import SystemMarket
    from pwm.game.global_inventory import BagItem, BagProfile
    from pwm.game.system_market import parse_system_market

    path = tmp_path / "market.toml"
    path.write_text(PROFILE.replace("[12, 9, 7]", "[7, 7]"))
    with pytest.raises(ValueError, match="Duplicate item references in system market category several"):
        ConfigFiles.load([path])
    bag = BagProfile(1, {7: BagItem(1, False)})
    data = {"page_size": 2, "categories": {"several": [7, 7]}}
    with pytest.raises(ValueError, match="Duplicate item references in system market category several"):
        parse_system_market(data, bag)
    data["categories"] = {"first": [7], "second": [7], "empty": []}
    assert parse_system_market(data, bag).categories == {"first": (7,), "second": (7,), "empty": ()}
    profile = SystemMarket.model_validate(data)
    profile.categories["first"].append(7)
    with pytest.raises(ValueError):
        parse_system_market(profile, bag)


@pytest.mark.parametrize("category_count", [0, 3])
def test_system_market_empty_stock_is_valid_for_runtime_but_not_full_acceptance(tmp_path, capsys, category_count):
    """Require at least one stocked category when a market is supplied for acceptance."""
    (tmp_path / "mask.bin").write_bytes(b"synthetic")
    path = tmp_path / "market.toml"
    empty = (
        PROFILE.replace(
            "categories.empty = []\ncategories.single = [9]\ncategories.several = [12, 9, 7]", "categories = {}"
        )
        if category_count == 0
        else PROFILE.replace("categories.single = [9]", "categories.single = []").replace("[12, 9, 7]", "[]")
    )
    path.write_text(empty)
    scene, options = game_options(configured_options(ConfigFiles.load([path])))
    assert "--game-system-market: supply at least one stocked category" in acceptance_gaps(scene, options)
    report = capsys.readouterr().out
    assert '"event": "acceptance_system_market"' in report
    assert f'"category_count": {category_count}' in report and '"stocked_categories": 0' in report
    with (
        LocalWorldServer(tmp_path / "world.sqlite3", port=0, allow_registration=True) as world,
        GlobalGameServer(world, 0, scene, **options) as game,
    ):
        assert len(game.system_market.categories) == category_count
        if category_count:
            assert game.system_market.page("empty", 1).items == ()
    path.write_text(PROFILE)
    scene, options = game_options(configured_options(ConfigFiles.load([path])))
    assert all("system-market" not in gap for gap in acceptance_gaps(scene, options))
    del options["system_market"]
    assert "--game-system-market: supply the system catalog" in acceptance_gaps(scene, options)


def test_mounted_firm_stock_follows_item_metadata(tmp_path):
    """Reload numeric categories from the item table while keeping the operator's item order."""
    (tmp_path / "mask.bin").write_bytes(b"synthetic")
    (tmp_path / "UsableItem_JD.txt").write_text(
        "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\n"
    )
    table = tmp_path / "CommonItem_JD.txt"
    path = tmp_path / "market.toml"
    header = PROFILE.split("[scenario.profiles.bag]")[0].replace(
        "[scenario.inputs]", '[scenario.inputs]\nbag_data = "."'
    )
    path.write_text(
        header
        + """[scenario.profiles.bag]
slots = 6
items.7.bound = true
items.9.bound = false
items.12.bound = false

[scenario.profiles.system_market]
page_size = 1
firm_items = [
    12, # first
    9, # second
    7, # third
]
"""
    )
    files = ConfigFiles.load([path])
    for code in ("1", "3", "99", "-1", "7", "439", ""):
        table.write_text(
            "Id\tMaxStackSize\tCanUse\tMinLevelRequire\tMaxLevelRequire\t"
            "NeedXiuZhenLv\tIsSeasonLimit\tProfessionRequire\tSexReq\tFirmBuyType\n"
            "7\t10\t0\t1\t999\t-1\t0\t-1\t-1\t1\n"
            "9\t10\t0\t1\t999\t-1\t0\t-1\t-1\t2\n"
            f"12\t10\t0\t1\t999\t-1\t0\t-1\t-1\t{code}\n"
        )
        scene, options = game_options(configured_options(files))
        if code not in ("1", "3"):
            with pytest.raises(ValueError, match="FirmBuyType.*12"):
                acceptance_gaps(scene, options)
            continue
        acceptance_gaps(scene, options)
        with (
            LocalWorldServer(tmp_path / "world.sqlite3", port=0, allow_registration=True) as world,
            GlobalGameServer(world, 0, scene, **options) as game,
        ):
            catalog = game.system_market
            assert tuple(catalog.categories) == ("1", "2", "3", "4")
            assert catalog.page("1", 1).items == ((12,) if code == "1" else (7,))
            if code == "1":
                assert catalog.page("1", 2).items == (7,)
            assert catalog.page("2", 1).items == (9,)
            assert catalog.page("3", 1).items == (() if code == "1" else (12,))
            assert catalog.page("4", 1).page_count == 0
    files.model.scenario.profiles.system_market.firm_items.reverse()
    files.save()
    assert path.read_text().index("7, # third") < path.read_text().index("12, # first")


@pytest.mark.parametrize(
    "stock", ["firm_items = [7, 7]", "firm_items = [true]", "firm_items = [7]\ncategories.x = [7]"]
)
def test_mounted_firm_stock_rejects_bad_selections(tmp_path, stock):
    """Reject duplicate or ill-typed references and competing category sources."""
    path = tmp_path / "market.toml"
    path.write_text(PROFILE.split("categories.empty")[0] + stock)
    with pytest.raises(ValueError):
        ConfigFiles.load([path])
