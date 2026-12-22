"""Keep paid catalogues disabled alongside authored virtual storefronts."""

from contextlib import contextmanager

import pytest
import test_global_game as fixture
import test_global_practice as practice
from protocol.fixture_fields import integer, scalar_fields
from test_local_world import request

from pwm.api.local_world import LocalWorldServer
from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import load_bag
from pwm.game.global_shop import BOUND_INGOTS, YUANBAO, wallet_balance

PROFILE = """[server]
game_port = 0

[scenario]
recharge_catalog = false

[scenario.inputs]
send_mask_file = "mask.bin"

[scenario.profiles.scene]
class_id = 11
spawn = [1, 2, 3]

[scenario.profiles.bag]
slots = 6
items.7 = {max_stack = 10, bound = true}

[scenario.profiles.mall]
starting_yuanbao = 100
offers.1 = {item_id = 7, stack = 1, price = 2, discount = 1, sell_start = -1, sell_end = -1, sale_start = -1, sale_end = -1}

[scenario.profiles.system_market]
page_size = 2
categories.materials = [7]

[scenario.profiles.currency_exchange]
rate = 10
fee = 0

[scenario.profiles.limit_shop]
version = 1
starting_bound_ingots = 40
offers.1 = {item_id = 7, stack = 1, price = 2, discount = 1, limit = 3, expires_at = 1800000000, show_sort = 1, shop_type = 0}

[scenario.profiles.token_shop]
version = 1
start = 20260101000000
end = 20261231235959
min_level = 1
starting_yuanbao = 100
coin_price = 1
coin_limit = 1
token_limit = 5
max_save_index = 0
offer = {goods_id = 7, save_index = 0, item_id = 7, stack = 1, count_limit = 2, min_level = 1, price = 1}
"""


@pytest.mark.parametrize("explicit", [False, True])
def test_extended_virtual_store_profile_does_not_open_paid_catalogues(tmp_path, explicit):
    """Restore paid-feature gates and virtual storefronts with the same role after restart.

    Args:
        tmp_path: Isolated configuration and database directory.
        explicit: Whether disabling the paid catalogue is explicit.
    """
    (tmp_path / "mask.bin").write_bytes(fixture.SERVER_MASK)
    config = tmp_path / "world.toml"
    config.write_text(PROFILE if explicit else PROFILE.replace("recharge_catalog = false\n", ""))
    files = ConfigFiles.load([config])
    _, args = parse_options(
        [],
        database=tmp_path / "world.sqlite3",
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=True,
        scenario=resolve_scenario(files),
    )
    scene, options = game_options(args)
    case = fixture.GlobalGameTest()

    @contextmanager
    def serve():
        """Open the same resolved profile on private listeners and the same disposable database.

        Yields:
            The local HTTP and game servers.
        """
        with (
            LocalWorldServer(tmp_path / "world.sqlite3", port=0, accounts=fixture.ACCOUNTS) as web,
            GlobalGameServer(web, 0, scene, **options) as game,
        ):
            web.game = game
            web.clock = lambda: 1795536000
            with fixture.running_listeners(web, game):
                yield web, game

    def replies(client):
        """Read all application packets up to the next heartbeat acknowledgement.

        Args:
            client: Connected test client.

        Returns:
            Response payloads by command.
        """
        return dict(practice.GlobalPracticeTest.replies(case, client))

    def check_entry(client, initial):
        """Verify feature configuration and available virtual catalogues on either login path.

        Args:
            client: Connected test client.
            initial: Responses received before entering the scene.
        """
        config_fields = dict(scalar_fields(initial[12035]))
        assert config_fields[1597] == 2147483647
        assert config_fields[1345] == config_fields[228] == 1
        client.send(10276, integer(1, 1))
        entry = replies(client)
        assert 12229 not in entry
        assert 10158 in entry
        for _ in range(2):
            client.send(10792)
            assert dict(scalar_fields(replies(client)[10289])) == {1: 0}
            client.send(11431)
            assert 10443 in replies(client)

    def holdings(web, game, role):
        """Read the virtual wallet and backpack together.

        Args:
            web: Local database owner.
            game: Server holding wallet defaults.
            role: Character ID.

        Returns:
            Inventory and both virtual balances.
        """
        with web.transaction() as database:
            return (
                load_bag(database, role),
                wallet_balance(database, role, YUANBAO, game.wallet_defaults[YUANBAO]),
                wallet_balance(database, role, BOUND_INGOTS, game.wallet_defaults[BOUND_INGOTS]),
            )

    def check_checkout(web, game, token, role):
        """Reject checkout and retain the configured virtual balances and inventory.

        Args:
            web: Local HTTP server.
            game: Server holding wallet defaults.
            token: Test account authorization.
            role: Character ID.
        """
        before = holdings(web, game, role)
        assert (
            request(
                web.server_port,
                "POST",
                f"/characters/{role}/wallet/test-recharges",
                token,
                {"action": "start", "order_id": "disabled-test", "product": "virtual"},
            )[0]
            == 404
        )
        assert holdings(web, game, role) == before

    with serve() as (web, game):
        assert game.mall and game.token_shop and game.limit_shop and game.currency_exchange and game.system_market
        token, ticket = case.ticket(web, fixture.TEST_KEY)
        with case.connect(game, ticket) as client:
            case.take(client, 10003)
            role = case.create(client, "VirtualStoreBuyer")
            check_entry(client, replies(client))
            assert holdings(web, game, role) == ({}, 100, 40)
            check_checkout(web, game, token, role)
            client.send(10148, integer(1, 1) + integer(2, 1) + integer(3, 0) + integer(4, 2))
            replies(client)
            assert holdings(web, game, role)[1:] == (98, 40)
            client.send(10941, integer(1, 1) + integer(2, 1) + integer(3, 1) + integer(4, 0))
            replies(client)
            purchased = holdings(web, game, role)
            assert purchased[1:] == (98, 39)
            assert [(item.item_id, item.quantity) for item in purchased[0].values()] == [(7, 2)]
            check_checkout(web, game, token, role)
    with serve() as (web, game):
        token, ticket = case.ticket(web, fixture.TEST_KEY)
        with case.connect(game, ticket) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            assert case.take(client, 12354) == {1: 0, 2: role}
            check_entry(client, replies(client))
            assert holdings(web, game, role) == purchased
            check_checkout(web, game, token, role)
