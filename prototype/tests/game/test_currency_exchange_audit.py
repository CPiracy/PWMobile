"""Audit virtual wallet conversion with a local synthetic role."""

from contextlib import closing
from functools import partial
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import test_global_game as fixture

from pwm.api.local_world import LocalWorldServer
from pwm.config.documents import ConfigFiles
from pwm.events import RequestDiagnostics
from pwm.game import global_currency_exchange as exchange
from pwm.game.global_game import GameHandler, GlobalGameServer, Scene
from pwm.game.global_shop import BOUND_INGOTS, GOLD_COIN, MAX_BALANCE, SILVER_COIN, SILVER_INGOTS, YUANBAO
from pwm.protocol.catalog import command_type

PROFILE = {"rate": 7, "fee": 2, "allow_silver_ingots": True, "allow_gold_ingots": True}
NEW_RATES = {"gold_coins_per_gold_ingot": 600, "silver_ingots_per_gold_ingot": 10}


@pytest.fixture
def profile(request):
    """Select the virtual conversion profile for the test.

    Args:
        request: Optional indirect pytest parameter.

    Returns:
        Explicit exchange settings.
    """
    return getattr(request, "param", PROFILE)


@pytest.fixture
def handler(tmp_path, profile):
    """Use the authored settlement and storage without an external client or payment routes.

    Args:
        tmp_path: Temporary database directory.
        profile: Exchange settings for this listener.

    Yields:
        Game handler and world for the synthetic role.
    """
    with (
        LocalWorldServer(tmp_path / "world.sqlite3", port=0, accounts=fixture.ACCOUNTS) as world,
        GlobalGameServer(
            world,
            0,
            Scene(11, fixture.SPAWN),
            send_mask=b"synthetic",
            currency_exchange=profile,
            starting_stats=fixture.LAB_STARTING_STATS,
        ) as game,
    ):
        role_id = game.create_role("local", "AuditWallet", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, (42, 131))["id"]
        handler = object.__new__(GameHandler)
        handler.server = game
        handler.account = SimpleNamespace(id="local")
        handler.role_id = role_id
        handler.reply = Mock()
        handler.publish_wallet = Mock()
        game.request_diagnostics = RequestDiagnostics()
        assert game.recharge_catalog is False and game.test_recharges is None
        yield handler, world


def balances(world, role_id):
    """Read the synthetic character's persisted wallet.

    Args:
        world: Local world for the test.
        role_id: Synthetic role identifier.

    Returns:
        Currency balances saved in the temporary SQLite database.
    """
    with closing(world.connect()) as database:
        return dict(
            database.execute("SELECT currency_type, balance FROM global_wallet WHERE character_id = ?", (role_id,))
        )


def convert(handler, source, target, amount):
    """Call the existing local exchange handler using its own request model.

    Args:
        handler: Synthetic game handler.
        source: Source of virtual units.
        target: Requested virtual units to receive.
        amount: Number of source units.
    """
    payload = command_type(exchange.REQUEST)(f1=source, f2=target, f3=amount, f4=1).SerializeToString()
    handler.exchange_coins(payload)


@pytest.mark.parametrize("level", [1, 44])
@pytest.mark.parametrize(("source", "credit"), [(GOLD_COIN, 12), (SILVER_INGOTS, 1200), (YUANBAO, 12000)])
def test_virtual_silver_conversion_at_different_levels(handler, level, source, credit):
    """Preserve all wallet rows on insufficient funds and apply the configured source rate.

    Args:
        handler: Local synthetic game and role.
        level: Test role level.
        source: Supported source of virtual funds.
        credit: Expected silver credit for two units.
    """
    game_handler, world = handler
    role = game_handler.role_id
    initial = {SILVER_COIN: 10, GOLD_COIN: 2, SILVER_INGOTS: 2, YUANBAO: 2, BOUND_INGOTS: 17}
    with closing(world.connect()) as database, database:
        database.execute("UPDATE global_role_stats SET level = ? WHERE character_id = ?", (level, role))
        database.executemany(
            "INSERT INTO global_wallet VALUES (?, ?, ?)", ((role, key, value) for key, value in initial.items())
        )
    convert(game_handler, source, SILVER_COIN, 3)
    assert balances(world, role) == initial
    assert not game_handler.publish_wallet.called
    game_handler.reply.assert_called_once_with(exchange.RESULT, command_type(exchange.RESULT)(f1=False, f2=1))
    game_handler.reply.reset_mock()
    convert(game_handler, source, SILVER_COIN, 2)
    expected = initial | {source: 0, SILVER_COIN: 10 + credit}
    assert balances(world, role) == expected
    game_handler.publish_wallet.assert_called_once_with({source: 0, SILVER_COIN: 10 + credit})
    game_handler.reply.assert_called_once_with(exchange.RESULT, command_type(exchange.RESULT)(f1=True, f2=1))
    game_handler.reply.reset_mock()
    game_handler.publish_wallet.reset_mock()
    convert(game_handler, source, SILVER_COIN, 1)
    assert balances(world, role) == expected
    assert not game_handler.publish_wallet.called
    game_handler.reply.assert_called_once_with(exchange.RESULT, command_type(exchange.RESULT)(f1=False, f2=1))


@pytest.mark.parametrize("profile", [PROFILE | NEW_RATES], indirect=True)
@pytest.mark.parametrize(("target", "rate"), [(GOLD_COIN, 600), (SILVER_INGOTS, 10)])
def test_gold_ingot_target_rollbacks_and_overflow(handler, monkeypatch, target, rate):
    """Credit exactly the configured target and roll back all invalid orders.

    Args:
        handler: Local synthetic game and role.
        monkeypatch: Captures diagnostic outcomes.
        target: Virtual receiver of the exchange.
        rate: Configured credit from one Gold Ingot.
    """
    game_handler, world = handler
    events = Mock()
    monkeypatch.setattr("pwm.events.record", events)
    role = game_handler.role_id
    with closing(world.connect()) as database, database:
        database.executemany(
            "INSERT INTO global_wallet VALUES (?, ?, ?)", ((role, YUANBAO, 2), (role, BOUND_INGOTS, 17))
        )
        database.execute(f"""
            CREATE TRIGGER refused_credit BEFORE INSERT ON global_wallet
            WHEN NEW.currency_type = {target} BEGIN SELECT RAISE(IGNORE); END
        """)
    initial = {YUANBAO: 2, BOUND_INGOTS: 17}
    convert(game_handler, YUANBAO, target, 1)
    assert balances(world, role) == initial
    assert not game_handler.publish_wallet.called
    assert events.call_args.kwargs["reason"] == "storage_error"
    with closing(world.connect()) as database, database:
        database.execute("DROP TRIGGER refused_credit")
        database.execute("INSERT INTO global_wallet VALUES (?, ?, ?)", (role, target, MAX_BALANCE - rate + 1))
    for _ in range(2):
        convert(game_handler, YUANBAO, target, 1)
    assert balances(world, role) == initial | {target: MAX_BALANCE - rate + 1}
    assert not game_handler.publish_wallet.called
    assert events.call_args.kwargs["reason"] == "transaction_rejected"
    with closing(world.connect()) as database, database:
        database.execute(
            "UPDATE global_wallet SET balance = ? WHERE character_id = ? AND currency_type = ?",
            (MAX_BALANCE - rate, role, target),
        )
    convert(game_handler, YUANBAO, target, 1)
    assert balances(world, role) == initial | {target: MAX_BALANCE, YUANBAO: 1}
    game_handler.publish_wallet.assert_called_once_with({YUANBAO: 1, target: MAX_BALANCE})


@pytest.mark.parametrize("profile", [PROFILE | NEW_RATES], indirect=True)
def test_exchange_diagnostics_distinguish_target_from_pair(handler, monkeypatch):
    """Reject other pairs independently of supported destination currencies.

    Args:
        handler: Local synthetic game and role.
        monkeypatch: Captures diagnostic outcomes.
    """
    game_handler, world = handler
    events = Mock()
    monkeypatch.setattr("pwm.events.record", events)
    before = balances(world, game_handler.role_id)
    for source, target in ((SILVER_COIN, GOLD_COIN), (GOLD_COIN, SILVER_INGOTS), (BOUND_INGOTS, SILVER_COIN)):
        convert(game_handler, source, target, 1)
        assert events.call_args.kwargs["reason"] == "transaction_rejected"
    convert(game_handler, YUANBAO, BOUND_INGOTS, 1)
    assert events.call_args.kwargs["reason"] == "unsupported_target"
    assert balances(world, game_handler.role_id) == before
    assert not game_handler.publish_wallet.called


@pytest.mark.parametrize(
    ("rates", "flags"),
    [
        ({}, {}),
        ({"gold_coins_per_gold_ingot": 600}, {230: 1}),
        ({"silver_ingots_per_gold_ingot": 10}, {231: 1}),
    ],
)
def test_advertise_only_configured_exchange_targets(tmp_path, rates, flags):
    """Expose each extra virtual target independently with checkout disabled.

    Args:
        tmp_path: Temporary database for one local account.
        rates: Optional conversion rates from the trial profile.
        flags: Additional exchange buttons expected at scene entry.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "buttons.sqlite3"
    factory = partial(GlobalGameServer, currency_exchange=PROFILE | rates)
    with (
        case.serve(game_factory=factory) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        assert game.recharge_catalog is False and game.test_recharges is None
        case.take(client, 10003)
        role = case.create(client, "Buttons")
        case.read_scene(client, role, config={228: 1, 229: 1, 587: 0} | flags)


@pytest.mark.parametrize(("level", "allow_silver_ingots"), [(1, False), (44, True)])
def test_local_ingot_exchange_targets_survive_restart(tmp_path, level, allow_silver_ingots):
    """Settle both configured destinations over the existing local exchange command.

    Args:
        tmp_path: Temporary profile and role database.
        level: Test character level.
        allow_silver_ingots: Whether the character can spend received Silver Ingots.
    """
    path = tmp_path / "exchange.toml"
    path.write_text(f"""[scenario.profiles.currency_exchange]
rate = 7
fee = 2
allow_gold_ingots = true
allow_silver_ingots = {str(allow_silver_ingots).lower()}
gold_coins_per_gold_ingot = 600
silver_ingots_per_gold_ingot = 10
""")
    profile = ConfigFiles.load([path]).model.scenario.profiles.currency_exchange.model_dump(exclude_none=True)
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "game.sqlite3"
    factory = partial(GlobalGameServer, currency_exchange=profile)
    serve = partial(case.serve, game_factory=factory, starting_stats=fixture.LAB_STARTING_STATS)
    initial = {YUANBAO: 4, BOUND_INGOTS: 17}
    with serve() as (web, game):
        assert game.recharge_catalog is False and game.test_recharges is None
        role = game.create_role("local", "IngotTargets", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, (42, 131))["id"]
        with closing(web.connect()) as database, database:
            database.execute("UPDATE global_role_stats SET level = ? WHERE character_id = ?", (level, role))
            database.executemany(
                "INSERT INTO global_wallet VALUES (?, ?, ?)", ((role, key, value) for key, value in initial.items())
            )
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, fixture.integer(1, role))
            assert case.take(client, 12354) == {1: 0, 2: role}
            case.read_scene(client, role, level, config={228: 1, 229: 1, 230: 1, 231: 1, 587: 0})
            client.send(10276, fixture.integer(1, 1))
            assert case.take(client, 12432) == {1: role, 10: 0, 11: 0, 12: 4, 13: 0}
            assert case.take(client, 12432)[5] == 49
            case.flush_commands(client)
            assert balances(web, role) == initial
            steps = (
                (YUANBAO, GOLD_COIN, 1, {11: 600, 12: 3}),
                (YUANBAO, SILVER_INGOTS, 2, {12: 1, 13: 20}),
                (GOLD_COIN, SILVER_COIN, 1, {10: 5, 11: 599}),
                (SILVER_INGOTS, SILVER_COIN, 1, {10: 605, 13: 19} if allow_silver_ingots else None),
                (YUANBAO, GOLD_COIN, 2, None),
                (YUANBAO, GOLD_COIN, 2, None),
            )
            for index, (source, target, amount, changes) in enumerate(steps, 1):
                before = balances(web, role)
                payload = command_type(exchange.REQUEST)(f1=source, f2=target, f3=amount, f4=index).SerializeToString()
                client.send(exchange.REQUEST, payload)
                if changes is not None:
                    assert case.take(client, 12432) == {1: role} | changes
                assert case.take(client, exchange.RESULT) == {1: int(changes is not None), 2: index}
                if changes is None:
                    assert balances(web, role) == before
            case.flush_commands(client)
            final = {
                SILVER_COIN: 605 if allow_silver_ingots else 5,
                GOLD_COIN: 599,
                YUANBAO: 1,
                SILVER_INGOTS: 19 if allow_silver_ingots else 20,
                BOUND_INGOTS: 17,
            }
            assert balances(web, role) == final

    with serve() as (web, game), case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
        case.take(client, 10003)
        client.send(11271, fixture.integer(1, role))
        assert case.take(client, 12354) == {1: 0, 2: role}
        case.read_scene(client, role, level, config={228: 1, 229: 1, 230: 1, 231: 1, 587: 0})
        client.send(10276, fixture.integer(1, 1))
        assert case.take(client, 12432) == {
            1: role,
            10: final[SILVER_COIN],
            11: final[GOLD_COIN],
            12: final[YUANBAO],
            13: final[SILVER_INGOTS],
        }
        assert balances(web, role) == final
