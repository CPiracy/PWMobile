"""Prepare a seller-menu control role before any virtual shop purchases."""

import test_global_game as fixture
from acceptance_profile import load_profile, serve_profile
from acceptance_trade import exchange, rows
from protocol.fixture_fields import integer

from pwm.db import roles
from pwm.game import global_common_limit_shop as pavilion
from pwm.game import global_limit_shop as limited
from pwm.game.global_inventory import load_bag
from pwm.game.global_shop import BOUND_INGOTS, ZHENBAO_COIN, wallet_balance
from pwm.protocol.catalog import command_type

SCENE = 592
PAVILION_REQUEST = integer(1, pavilion.PAVILION_SHOP_TYPE)
CONTROL_TIME = 1798000000


def catalogue(packets, message):
    """Decode the single expected catalogue in a loopback response.

    Args:
        packets: Responses in their original order.
        message: Catalogue opcode expected from the server.

    Returns:
        Parsed catalogue, including its parallel columns.
    """
    (body,) = [body for number, body in packets if number == message]
    return command_type(message).FromString(body)


def test_prepare_limit_shop_role(tmp_path):
    """Verify role admission and preserve the opening wallet for manual purchases.

    Args:
        tmp_path: Directory for the disposable world database.
    """
    database = tmp_path / "limit-shop.sqlite3"
    with serve_profile(load_profile(), database, {"local": fixture.TEST_KEY}, clock=lambda: CONTROL_TIME) as (_, game):
        prepare_limit_account(game, "local", fixture.TEST_KEY)
    print(f"database={database}")


def prepare_limit_account(game, owner, key):
    """Verify all three unspent offers and the Pavilion for a prepared owner.

    Args:
        game: Active diagnostic listener.
        owner: Owner of the new character.
        key: Temporary login key for this owner.
    """
    case = fixture.GlobalGameTest()
    web = game.world
    assert not game.recharge_catalog and game.test_recharges is None
    assert not game.common_limit_shop.weekly_quota
    role = game.create_role(owner, "LimitShopReady", {2: 0, 3: 9, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
    with web.transaction(write=True) as db:
        roles.save_stats(db, role, level=99)
    with case.connect(game, case.ticket(web, key)[1]) as client:
        case.take(client, 10003)
        selected = exchange(client, 11271, integer(1, role))
        assert rows(selected, 12354) == [{1: 0, 2: role}]
        (config,) = rows(selected, 12035)
        assert (config[limited.OPEN_LIMIT_SHOP_FIELD], config[pavilion.OPEN_PAVILION_FIELD]) == (1, 1)
        assert rows(selected, 10954)[0][1] == SCENE
        entered = exchange(client, 10276, integer(1, 1))
        assert rows(entered, limited.HOURGLASS_SYNC) == [{1: 0, 6: 1}]
        initial = catalogue(entered, limited.SYNC)
        assert catalogue(exchange(client, limited.REQUEST), limited.SYNC) == initial
        assert initial.f1 == 1
        assert list(initial.f8) == [-1, -1, -1] and list(initial.f12) == [limited.DAILY] * 3
        assert list(
            zip(initial.f9, initial.f15, initial.f2, initial.f4, initial.f5, initial.f6, initial.f7, strict=True)
        ) == [
            (0, 0, 2075, BOUND_INGOTS, 2, 1, 3),
            (101, 1, 2080, BOUND_INGOTS, 5, 3, 1),
            (102, 3, 718, BOUND_INGOTS, 6, 4, 1),
        ]
        shop = catalogue(
            exchange(client, pavilion.REQUEST_COMMON_LIMIT_SHOP, PAVILION_REQUEST), pavilion.SYNC_COMMON_LIMIT_SHOP
        )
        assert (list(shop.f1), list(shop.f3), list(shop.f9)) == ([pavilion.PAVILION_SHOP_TYPE], [1], [-1])
        assert list(zip(shop.f7, shop.f2, shop.f4, shop.f5, shop.f6, shop.f10, strict=True)) == [
            (3, 1297, ZHENBAO_COIN, 5, 1, pavilion.LIFETIME_LIMIT)
        ]
        assert (
            catalogue(
                exchange(client, pavilion.REQUEST_COMMON_LIMIT_SHOP, PAVILION_REQUEST),
                pavilion.SYNC_COMMON_LIMIT_SHOP,
            )
            == shop
        )
        assert rows(exchange(client, 10792), 10289) == [{1: 0}]
    with web.transaction() as db:
        assert not load_bag(db, role)
        assert [wallet_balance(db, role, key, game.wallet_defaults[key]) for key in (BOUND_INGOTS, ZHENBAO_COIN)] == [
            200,
            20,
        ]
    print(f"LimitShopReady account={owner} role={role} level=99 scene={SCENE}/1")
