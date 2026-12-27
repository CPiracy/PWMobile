"""Verify the display-only Firm catalog through the native TCP listener."""

import json
from contextlib import closing
from functools import partial

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
from protocol.fixture_fields import integer

from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import BagItem, BagProfile
from pwm.game.system_market import parse_system_market
from pwm.protocol.catalog import command_type

REQUEST, RESPONSE = 10750, 12940
ALL = b"\x08" + b"\xff" * 9 + b"\x01"


def replies(client):
    """Collect application responses until the heartbeat confirms processing."""
    client.send(1)
    for code, payload in walk_fixture.pending_packets(client, 2):
        if code == 2:
            return
        yield code, payload


def assert_no_listing(client, payload, *, opcode=REQUEST):
    """Verify that the request did not produce a listing or transaction response."""
    client.send(opcode, payload)
    assert {RESPONSE, 11523, 11260}.isdisjoint(code for code, _ in replies(client))


def list_market(client):
    """Read the real protobuf listing, including when its body is empty."""
    client.send(REQUEST, ALL)
    packets = [command_type(RESPONSE).FromString(body) for code, body in replies(client) if code == RESPONSE]
    assert len(packets) == 1
    return packets[0]


def test_firm_native_listing_repeats_and_reloads_without_purchases(tmp_path, capsys):
    """List ordered categories and refuse buys or sells on a display-only profile."""
    bag = BagProfile(4, {key: BagItem(1, False, firm_buy_type="2" if key == 41 else "1") for key in range(31, 42)})
    case = walk_fixture.ArrivalWalkTest()
    case.database = tmp_path / "firm.sqlite"
    ids = list(range(40, 30, -1))
    for stock, prices, order, groups in (
        ([41, *ids], {str(key): key * 3 for key in range(31, 42)}, [*ids, 41], [1] * 10 + [2]),
        ([41], {"41": 51}, [41], [2]),
        ([], {}, [], []),
    ):
        config = {"page_size": 2, "firm_items": stock, "native_prices": prices}
        create_game = partial(GlobalGameServer, system_market=config, request_diagnostics=True)
        with case.serve(bag=bag, game_factory=create_game) as (web, game):
            with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
                case.take(client, 10003)
                if len(stock) > 1:
                    role = case.create(client, "FirmReader")
                else:
                    client.send(11271, integer(1, role))
                    case.reply(client, 12354)
                case.assignment(client, role, 11, before_ack=lambda: assert_no_listing(client, ALL))
                with closing(web.connect()) as database:
                    before = tuple(database.iterdump())

                expected = command_type(RESPONSE)(
                    f1=order,
                    f2=order,
                    f3=[0] * len(order),
                    f4=[prices[str(key)] for key in order],
                    f5=groups,
                    f6=[0] * len(order),
                    f7=[False] * len(order),
                )
                assert list_market(client) == expected
                assert list_market(client) == expected
                for payload in (b"", integer(1, 0), integer(1, 1), ALL + ALL, ALL + integer(2, 1), b"\x08"):
                    assert_no_listing(client, payload)
                assert_no_listing(client, integer(1, 41) + integer(2, 1) + integer(3, 2) + integer(4, 41), opcode=11219)
                assert_no_listing(client, integer(1, 41) + integer(2, 1), opcode=11363)
                with closing(web.connect()) as database:
                    assert tuple(database.iterdump()) == before
    diagnostics = map(json.loads, capsys.readouterr().out.splitlines())
    snapshots = [
        event
        for event in diagnostics
        if event.get("operation") == "list_firm" and event["event"] == "game_request_accepted"
    ]
    assert len(snapshots) == 3
    assert all(event["transition"] == "catalog_sent" for event in snapshots)


@pytest.mark.parametrize(
    "prices",
    ({}, {"31": 0}, {"31": -1}, {"31": True}, {"31": 2**31}, {"31": 5, "32": 6}),
)
def test_firm_native_catalog_refuses_missing_invalid_or_unselected_prices(prices):
    """Reject incomplete or invalid display prices before serving any listing."""
    bag = BagProfile(4, {key: BagItem(1, False, firm_buy_type="1") for key in (31, 32)})
    with pytest.raises(ValueError):
        parse_system_market({"page_size": 2, "firm_items": [31], "native_prices": prices}, bag)


def test_firm_native_grid_accepts_64_items_and_refuses_65():
    """Respect the eight pages of eight entries used by the stock client."""
    bag = BagProfile(4, {key: BagItem(1, False, firm_buy_type="1") for key in range(1, 66)})
    profile = {
        "page_size": 10,
        "firm_items": list(range(1, 65)),
        "native_prices": {str(key): 10 for key in range(1, 65)},
    }
    loaded = parse_system_market(profile, bag)
    assert len(command_type(RESPONSE).FromString(loaded.firm_packet).f1) == 64
    profile["firm_items"].append(65)
    profile["native_prices"]["65"] = 10
    with pytest.raises(ValueError, match="at most 64 items"):
        parse_system_market(profile, bag)
