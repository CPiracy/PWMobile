"""Verify the display-only Firm preview against a composed local world."""

import json
from contextlib import closing
from urllib.parse import urlencode

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
from acceptance_profile import load_profile, serve_profile
from prepare_firm_preview import firm_preview
from protocol.fixture_fields import integer
from test_local_world import request
from test_system_market_tcp import ALL, assert_no_listing, list_market

ROUTE = "/world/system-market"


@pytest.fixture(scope="module")
def ordinary():
    """Load the operator's ordinary composed profile."""
    return load_profile()


def override(base, output, *, http_only=False):
    """Load a portable generated profile through the actual launch option."""
    settings = firm_preview(base[3], http_only=http_only)
    output.write_text(json.dumps(settings), encoding="utf-8")
    return load_profile(argv=("--game-system-market", str(output))), settings


def page(port, token, category, number):
    """Request an explicit page through the local HTTP endpoint."""
    query = urlencode({"category": category, "page": number})
    return request(port, "GET", f"{ROUTE}?{query}", token)


def dump_database(world):
    """Read persisted data without changing it."""
    with closing(world.connect()) as database:
        return tuple(database.iterdump())


def test_firm_preview_is_opt_in_and_returns_empty_category(tmp_path, ordinary):
    """Switch profiles with the same role and verify display-only admission and stock."""
    case = walk_fixture.ArrivalWalkTest()
    database = tmp_path / "firm-preview.sqlite"
    preview, settings = override(ordinary, tmp_path / "firm-preview.json")
    with serve_profile(ordinary, database, fixture.ACCOUNTS) as (world, game):
        assert game.system_market.firm_packet is None
        start = game.start_scenes.get(1, game.scene).class_id
        with case.connect(game, case.ticket(world, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "FirmPreviewReader")
            case.assignment(client, role, start)
            assert_no_listing(client, ALL)

    with serve_profile(preview, database, fixture.ACCOUNTS) as (world, game):
        assert not game.recharge_catalog and game.test_recharges is None
        groups = game.system_market.categories
        assert [len(items) for items in groups.values()] == [17, 2, 0, 1]
        token, ticket = case.ticket(world, fixture.TEST_KEY)
        with case.connect(game, ticket) as client:
            case.take(client, 10003)
            assert_no_listing(client, ALL)
            client.send(11271, integer(1, role))
            case.reply(client, 12354)
            case.assignment(client, role, start, before_ack=lambda: assert_no_listing(client, ALL))
            before = dump_database(world)

            listing = list_market(client)
            assert list(listing.f1) == list(listing.f2) == settings["firm_items"]
            assert list(listing.f4) == list(settings["native_prices"].values())
            assert list(listing.f5) == [1] * 17 + [2] * 2 + [4]
            assert list(listing.f3) == list(listing.f6) == [0] * 20
            assert list(listing.f7) == [False] * 20
            assert list_market(client) == listing

            port = world.server_port
            assert page(port, token, "1", 3) == (
                200,
                {"category": "1", "page": 3, "page_count": 3, "items": list(groups["1"][16:])},
            )
            assert page(port, token, "3", 1) == (200, {"category": "3", "page": 1, "page_count": 0, "items": []})
            assert page(port, token, "3", 2) == (400, {"error": "invalid_system_market_page"})
            assert page(port, token, "1", 1) == (
                200,
                {"category": "1", "page": 1, "page_count": 3, "items": list(groups["1"][:8])},
            )

            item = settings["firm_items"][0]
            assert_no_listing(client, integer(1, item) + integer(2, 1) + integer(3, 1) + integer(4, item), opcode=11219)
            assert_no_listing(client, integer(1, item) + integer(2, 1), opcode=11363)
            assert dump_database(world) == before
    print("Firm preview: native group sizes 17/2/0/1, empty category after a populated page")


def test_full_http_market_uses_eight_items_without_native_grid_limit(tmp_path, ordinary):
    """Read the whole mounted shelf at eight items per response."""
    profile, settings = override(ordinary, tmp_path / "firm-http.json", http_only=True)
    assert settings["firm_items"] == ordinary[3]["system_market"]["firm_items"]
    with serve_profile(profile, tmp_path / "firm-http.sqlite", fixture.ACCOUNTS) as (world, game):
        assert game.system_market.firm_packet is None
        token, _ = walk_fixture.ArrivalWalkTest().ticket(world, fixture.TEST_KEY)
        before = dump_database(world)
        groups = game.system_market.categories
        assert set(item for items in groups.values() for item in items) == set(settings["firm_items"])
        for category, items in groups.items():
            count = (len(items) + 7) // 8
            for number in range(1, max(count, 1) + 1):
                assert page(world.server_port, token, category, number) == (
                    200,
                    {
                        "category": category,
                        "page": number,
                        "page_count": count,
                        "items": list(items[(number - 1) * 8 : number * 8]),
                    },
                )
            assert page(world.server_port, token, category, max(count, 1) + 1) == (
                400,
                {"error": "invalid_system_market_page"},
            )
            tail = len(items[(max(count, 1) - 1) * 8 :])
            print(f"Firm HTTP-only category {category}: {len(items)} items, {count} pages, last page {tail} items")
        assert dump_database(world) == before
