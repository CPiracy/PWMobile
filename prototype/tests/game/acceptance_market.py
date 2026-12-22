"""Check the mounted system market on a disposable acceptance database."""

from contextlib import closing
from functools import partial

import pytest
import test_global_game as fixture
from acceptance_profile import load_profile, serve_profile

from pwm.game.global_item_data import read_selected_rows


def test_mounted_system_market_pages_after_restart(tmp_path):
    """Preserve configured stock, category order and world state across catalogue reads.

    Args:
        tmp_path: Isolated directory for the acceptance database.
    """
    profile = load_profile()
    _, args, _, options = profile
    assert not options.get("test_recharges") and not options.get("recharge_catalog")
    settings = options["system_market"]
    selected = settings["firm_items"]
    page_size = settings["page_size"]
    assert selected and len(selected) == len(set(selected))
    metadata = read_selected_rows(args.game_bag_data, "CommonItem", ("FirmBuyType",), set(map(str, selected)))
    assert set(metadata) == set(map(str, selected))
    expected = {key: [] for key in ("1", "2", "3", "4")}
    for item in selected:
        expected[metadata[str(item)]["FirmBuyType"]].append(item)

    database = tmp_path / "market.sqlite3"
    serve = partial(serve_profile, profile, database, fixture.ACCOUNTS, clock=lambda: 1_798_000_000)
    initial_state = None
    for restored in (False, True):
        with serve() as (web, game):
            assert game.test_recharges is None and not game.recharge_catalog
            if not restored:
                job, sex = min(options["creation_models"])
                assert game.create_role("local", "MarketReader", {2: sex, 3: job}, [])["id"] > 0
            with closing(web.connect()) as db:
                before = tuple(db.iterdump())
            state = sorted(row for row in before if row.startswith("INSERT INTO "))
            if restored:
                assert state == initial_state
            catalog = game.system_market
            assert catalog.page_size == page_size
            assert tuple(catalog.categories) == tuple(expected)
            for category, items in expected.items():
                assert all(item in game.bag.items for item in items)
                assert catalog.categories[category] == tuple(items)
                count = (len(items) + page_size - 1) // page_size
                for number in reversed(range(1, max(count, 1) + 1)):
                    page = catalog.page(category, number)
                    assert page.page_count == count
                    assert page.items == tuple(items[(number - 1) * page_size : number * page_size])
                for invalid in (-1, 0, True, max(count, 1) + 1):
                    with pytest.raises(ValueError):
                        catalog.page(category, invalid)
            with pytest.raises(ValueError):
                catalog.page("", 1)
            with closing(web.connect()) as db:
                assert tuple(db.iterdump()) == before
            initial_state = state
    print(f"System market retained {len(selected)} items: {[(key, len(items)) for key, items in expected.items()]}")
