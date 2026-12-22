"""Reload an edited limited storefront without losing purchases."""

from contextlib import closing, contextmanager
from functools import partial
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import test_global_game as fixture
import test_global_practice as practice_fixture
from protocol.fixture_fields import scalar_fields

from pwm.config.documents import ConfigFiles
from pwm.game.global_world_time import calendar

PROFILE = """[scenario.profiles.limit_shop]
version = 6
starting_bound_ingots = 300

[scenario.profiles.limit_shop.offers.37]
item_id = 4950
stack = 1
price = 170
discount = 98
limit = 1
starts_at = 1000
expires_at = 1500
show_sort = 41
shop_type = 0
max_level = 1
"""
TIME_STORE_OFFER = """
[scenario.profiles.limit_shop.offers.38]
item_id = 4950
stack = 1
price = 170
discount = 98
limit = 1
starts_at = 1100
expires_at = 1600
show_sort = 42
shop_type = 1
"""
BAG = {"slots": 2, "items": {"4950": {"max_stack": 10, "bound": True}}}


@pytest.fixture
def loopback():
    """Yield the isolated game test fixture and clean up its SQLite state.

    Yields:
        Test fixture with a fresh world database.
    """
    case = fixture.GlobalGameTest()
    case.setUp()
    try:
        yield case
    finally:
        case.doCleanups()


def game_factory(path, clock, world, *args, **kwargs):
    """Reload the current catalogue for each listener.

    Args:
        path: Sale settings document.
        clock: Controlled world clock.
        world: Local test world.
        args: Positional listener arguments.
        kwargs: Keyword listener arguments.

    Returns:
        Listener using the current TOML catalogue.
    """
    world.clock = lambda: clock.now
    profile = ConfigFiles.load([path]).model.scenario.profiles.limit_shop
    return fixture.GlobalGameServer(world, *args, limit_shop=profile.model_dump(exclude_none=True), **kwargs)


@contextmanager
def session(case, factory, *, role=None, visible=False, balance=None, starting_stats=None, level=1, progression=None):
    """Restart the world and enter with the selected character.

    Args:
        case: Isolated test fixture.
        factory: Listener constructor.
        role: Existing role identifier, or None to create one.
        visible: Expected Timed Offer visibility.
        balance: Expected wallet balance, if its currency is configured.
        starting_stats: Optional initial role stats for level-change checks.
        level: Expected level in the selected role snapshot.
        progression: Optional advancement rules for the test world.

    Yields:
        World, connected client and selected role identifier.
    """
    with (
        case.serve(bag=BAG, game_factory=factory, starting_stats=starting_stats, progression=progression) as (
            web,
            game,
        ),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, 10003)
        creating = role is None
        if creating:
            role = case.create(client, "ReloadOffers")
        else:
            client.send(11271, fixture.integer(1, role))
            assert case.take(client, 12354) == {1: 0, 2: role}
        case.read_scene(client, role, level, config={587: 0, 690: int(visible)})
        client.send(10276, fixture.integer(1, 1))
        case.take(client, 11606)
        if not creating:
            case.take_body(client, 10408)
        if balance is not None:
            assert case.take(client, 12432)[51] == balance
        yield web, client, role


def order(client, version, index):
    """Submit a single purchase.

    Args:
        client: Connected character.
        version: Requested catalogue version.
        index: Requested offer index.
    """
    client.send(10941, b"".join(fixture.integer(tag, value) for tag, value in enumerate((version, index, 1, 0), 1)))


def catalogue(case, client, version, indices, quotas, *, bought=False, hourglass=None):
    """Check the ordered catalogue and optional Time Store gate.

    Args:
        case: Isolated test fixture.
        client: Connected character.
        version: Expected catalogue version.
        indices: Expected ordered offer indices.
        quotas: Expected remaining purchase counts.
        bought: Whether a purchase was just confirmed.
        hourglass: Expected Time Store visibility when published.
    """
    fields = case.take(client, 10158, repeated=True)
    assert fields[0] == (1, version)
    assert [value for tag, value in fields if tag == 9] == indices
    assert [value for tag, value in fields if tag == 7] == quotas
    assert (13, int(bought)) in fields
    if hourglass is not None:
        assert case.take(client, 10787, repeated=True) == [(1, 0), (6, int(hourglass))]


def purchase_state(web):
    """Read the committed balance, inventory and quotas.

    Args:
        web: Server storing the character's state.

    Returns:
        Lists of wallet, bag and quota records.
    """
    queries = (
        "SELECT balance FROM global_wallet WHERE currency_type = 4",
        "SELECT item_id, quantity FROM global_bag",
        "SELECT goods_index, quantity FROM global_limit_shop_purchases ORDER BY goods_index",
    )
    with closing(web.connect()) as database:
        return tuple([tuple(row) for row in database.execute(query)] for query in queries)


def test_reload_limited_storefront_after_toml_edit(loopback, tmp_path):
    """Keep the day's purchase quota while editing and restarting both storefronts.

    Args:
        loopback: Isolated test fixture.
        tmp_path: Directory for independent sale settings.
    """
    case = loopback
    path = tmp_path / "offers.toml"
    path.write_text(PROFILE)
    clock = SimpleNamespace(now=999)
    connect = partial(session, case, partial(game_factory, path, clock))

    with connect(balance=300) as (web, client, role):
        catalogue(case, client, 6, [], [])
        clock.now = 1000
        client.send(12396)
        fixture.assert_game_config(case, client, {587: 0, 690: 1})
        catalogue(case, client, 6, [37], [1])
        order(client, 6, 37)
        case.take_body(client, 10408)
        assert case.take(client, 12432)[51] == 202
        catalogue(case, client, 6, [37], [0], bought=True)
        assert purchase_state(web) == ([(202,)], [(4950, 1)], [(37, 1)])

    edited = PROFILE.replace("version = 6", "version = 7").replace("limit = 1", "limit = 2") + TIME_STORE_OFFER
    path.write_text(edited)
    clock.now = 1099
    with connect(role=role, visible=True, balance=202) as (web, client, _):
        catalogue(case, client, 7, [37], [1], hourglass=False)
        before = purchase_state(web)
        order(client, 6, 37)
        order(client, 7, 38)
        case.flush_commands(client)
        assert purchase_state(web) == before
        clock.now = 1100
        client.send(12396)
        catalogue(case, client, 7, [37, 38], [1, 1], hourglass=True)
        order(client, 7, 38)
        case.take_body(client, 10408)
        assert case.take(client, 12432)[51] == 104
        catalogue(case, client, 7, [37, 38], [1, 0], bought=True, hourglass=True)
        committed = ([(104,)], [(4950, 2)], [(37, 1), (38, 1)])
        order(client, 7, 38)
        case.flush_commands(client)
        assert purchase_state(web) == committed

    path.write_text(edited.replace("version = 7", "version = 7\nenabled = false"))
    clock.now = 1200
    with connect(role=role) as (web, client, _):
        case.flush_commands(client)
        order(client, 7, 37)
        case.flush_commands(client)
        assert purchase_state(web) == committed

    path.write_text(edited)
    clock.now = 1300
    with connect(role=role, visible=True, balance=104) as (web, client, _):
        catalogue(case, client, 7, [37, 38], [1, 0], hourglass=True)
        clock.now = 1500
        client.send(12396)
        catalogue(case, client, 7, [38], [0], hourglass=True)
        fixture.assert_game_config(case, client, {587: 0, 690: 0})
        order(client, 7, 37)
        case.flush_commands(client)
        assert purchase_state(web) == committed
        clock.now = 1600
        client.send(12396)
        catalogue(case, client, 7, [], [], hourglass=False)
        order(client, 7, 38)
        case.flush_commands(client)
        assert purchase_state(web) == committed


@pytest.mark.parametrize("shop_type", [0, 1, 3])
@pytest.mark.parametrize("maximum", [1, 2])
def test_level_up_refreshes_only_changed_storefronts(loopback, tmp_path, shop_type, maximum):
    """Update an expired level gate without waiting for another shop request.

    Args:
        loopback: Isolated test world.
        tmp_path: Directory for the local storefront configuration.
        shop_type: Ordinary or timed catalogue.
        maximum: Last eligible level for this offer.
    """
    case = loopback
    path = tmp_path / "offers.toml"
    path.write_text(
        PROFILE.replace("shop_type = 0", f"shop_type = {shop_type}").replace("max_level = 1", f"max_level = {maximum}")
    )
    rules = {"1": {"exp_required": 25, "stat_increases": {"strength": 1}}}
    factory = partial(game_factory, path, SimpleNamespace(now=1000))
    with session(
        case, factory, visible=not shop_type, balance=300, starting_stats=fixture.LAB_STARTING_STATS, progression=rules
    ) as (web, client, role):
        if shop_type:
            fixture.assert_game_config(case, client, {587: 0, 690: 1})
        catalogue(case, client, 6, [37], [1], hourglass=True if shop_type else None)
        if shop_type:
            fixture.assert_game_config(case, client, {587: 0, 690: 0})
        case.take(client, 12432)
        with closing(web.connect()) as database, database:
            assert (
                database.execute(
                    "UPDATE global_role_stats SET experience = 25 WHERE character_id = ?", (role,)
                ).rowcount
                == 1
            )
        before = purchase_state(web)
        client.send(10381, fixture.integer(1, 0))
        assert case.take(client, 10716) == {1: role, 20: 2}
        if maximum == 1:
            if not shop_type:
                fixture.assert_game_config(case, client, {587: 0, 690: 0})
            catalogue(case, client, 6, [], [], hourglass=False if shop_type else None)
        case.take(client, 12432)
        case.flush_commands(client)
        assert purchase_state(web) == before


@pytest.mark.parametrize("refresh_before_purchase", [False, True])
@pytest.mark.parametrize("shop_type", [1, 3])
def test_limit_shop_visibility_tracks_level_and_time_without_resetting_quota(
    loopback, tmp_path, refresh_before_purchase, shop_type
):
    """Filter both storefronts by the saved level, preserving earlier purchases.

    Args:
        loopback: Isolated test fixture.
        tmp_path: Directory for independent sale settings.
        refresh_before_purchase: Whether the new level is fetched before the next order.
        shop_type: Either configured Time Store offer type.
    """
    case = loopback
    path = tmp_path / "offers.toml"
    ordinary = PROFILE.replace("limit = 1", "limit = 2").replace("expires_at = 1500", "expires_at = 1010")
    timed = TIME_STORE_OFFER.replace("limit = 1", "limit = 2").replace("starts_at = 1100", "starts_at = 1005")
    timed = timed.replace("expires_at = 1600", "expires_at = 1015").replace("shop_type = 1", f"shop_type = {shop_type}")
    timed += "max_level = 44\n"
    path.write_text(ordinary + timed)
    clock = SimpleNamespace(now=1000)
    connect = partial(session, case, partial(game_factory, path, clock), starting_stats=fixture.LAB_STARTING_STATS)

    def set_level(web, role, level):
        """Persist the changed level before the next request in the same session."""
        with closing(web.connect()) as database, database:
            assert (
                database.execute(
                    "UPDATE global_role_stats SET level = ? WHERE character_id = ?", (level, role)
                ).rowcount
                == 1
            )

    with connect(visible=True, balance=300) as (web, client, role):
        catalogue(case, client, 6, [37], [2], hourglass=False)
        case.take(client, 12432)
        order(client, 6, 37)
        case.take_body(client, 10408)
        assert case.take(client, 12432)[51] == 202
        catalogue(case, client, 6, [37], [1], bought=True, hourglass=False)

        clock.now = 1005
        client.send(12396)
        catalogue(case, client, 6, [37, 38], [1, 2], hourglass=True)
        set_level(web, role, 44)
        before = purchase_state(web)
        order(client, 6, 37)
        case.flush_commands(client)
        assert purchase_state(web) == before
        if refresh_before_purchase:
            client.send(12396)
            catalogue(case, client, 6, [38], [2], hourglass=True)
            fixture.assert_game_config(case, client, {587: 0, 690: 0})
        with closing(web.connect()) as database, database:
            database.execute("""
                CREATE TRIGGER skip_timed_quota BEFORE INSERT ON global_limit_shop_purchases
                WHEN NEW.goods_index = 38 BEGIN SELECT RAISE(IGNORE); END
                """)
        order(client, 6, 38)
        case.flush_commands(client)
        assert purchase_state(web) == before
        with closing(web.connect()) as database, database:
            database.execute("DROP TRIGGER skip_timed_quota")
        order(client, 6, 38)
        case.take_body(client, 10408)
        assert case.take(client, 12432)[51] == 104
        if refresh_before_purchase:
            fixture.assert_game_config(case, client, {587: 0, 690: 1})
        catalogue(case, client, 6, [38], [1], bought=True, hourglass=True)
        fixture.assert_game_config(case, client, {587: 0, 690: 0})
        committed = ([(104,)], [(4950, 2)], [(37, 1), (38, 1)])
        assert purchase_state(web) == committed

    clock.now = 1009.75
    with connect(role=role, visible=False, balance=104, level=44) as (web, client, _):
        fixture.assert_game_config(case, client, {587: 0, 690: 1})
        catalogue(case, client, 6, [38], [1], hourglass=True)
        fixture.assert_game_config(case, client, {587: 0, 690: 0})
        case.take(client, 12432)
        set_level(web, role, 1)
        client.send(12396)
        fixture.assert_game_config(case, client, {587: 0, 690: 1})
        catalogue(case, client, 6, [37, 38], [1, 1], hourglass=True)
        clock.now = 1010
        client.send(12396)
        catalogue(case, client, 6, [38], [1], hourglass=True)
        fixture.assert_game_config(case, client, {587: 0, 690: 0})
        order(client, 6, 37)
        case.flush_commands(client)
        assert purchase_state(web) == committed
        set_level(web, role, 45)
        order(client, 6, 38)
        case.flush_commands(client)
        assert purchase_state(web) == committed
        client.send(12396)
        catalogue(case, client, 6, [], [], hourglass=False)
        set_level(web, role, 44)
        client.send(12396)
        fixture.assert_game_config(case, client, {587: 0, 690: 1})
        catalogue(case, client, 6, [38], [1], hourglass=True)
        fixture.assert_game_config(case, client, {587: 0, 690: 0})
        clock.now = 1015
        order(client, 6, 38)
        case.flush_commands(client)
        assert purchase_state(web) == committed
        client.send(12396)
        catalogue(case, client, 6, [], [], hourglass=False)
        assert purchase_state(web) == committed


@pytest.mark.parametrize("scene_players", [False, True])
def test_timed_catalogue_changes_without_a_manual_request(loopback, tmp_path, scene_players):
    """Publish the opening, rotating and closing timed catalogues during the normal world tick.

    Args:
        loopback: Isolated test fixture.
        tmp_path: Directory for independent sale settings.
        scene_players: Use queued scene updates when enabled.
    """
    case = loopback
    path = tmp_path / "timed.toml"
    first = TIME_STORE_OFFER.replace("expires_at = 1600", "expires_at = 1110")
    second = (
        TIME_STORE_OFFER.replace("offers.38", "offers.39")
        .replace("starts_at = 1100", "starts_at = 1110")
        .replace("expires_at = 1600", "expires_at = 1120")
        .replace("shop_type = 1", "shop_type = 3")
    )
    path.write_text(PROFILE.split("[scenario.profiles.limit_shop.offers.37]")[0] + first + second)
    clock = SimpleNamespace(now=1099)
    factory = partial(game_factory, path, clock, scene_players=scene_players)
    service = fixture.GlobalGameServer.service_actions
    with (
        patch.object(fixture.GlobalGameServer, "service_actions", return_value=None),
        case.serve(bag=BAG, game_factory=factory) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, 10003)
        role = case.create(client, "TimedClock")
        case.read_scene(client, role, config={587: 0, 690: 0})
        client.send(10276, fixture.integer(1, 1))
        case.take(client, 11606)
        assert case.take(client, 12432)[51] == 300
        catalogue(case, client, 6, [], [], hourglass=False)
        practice_fixture.GlobalPracticeTest.replies(case, client)

        tick_done = Event()
        tick = fixture.GameHandler.periodic_update

        def run_tick(handler):
            """Signal completion of the actual periodic update, including queued mode.

            Args:
                handler: Active game connection.
            """
            tick(handler)
            tick_done.set()

        for now, expected, refresh in (
            (1099, [], False),
            (1100, [38], True),
            (1101, [38], False),
            (1110, [39], True),
            (1120, [], True),
            (1121, [], False),
        ):
            clock.now = now
            game.next_heartbeat = 0
            tick_done.clear()
            with patch.object(fixture.GameHandler, "periodic_update", run_tick):
                service(game)
                assert tick_done.wait(3)
            replies = practice_fixture.GlobalPracticeTest.replies(case, client)
            snapshots = [list(scalar_fields(body)) for command, body in replies if command == 10158]
            hourglass = [dict(scalar_fields(body))[6] for command, body in replies if command == 10787]
            if refresh:
                assert len(snapshots) == 1
                assert [value for tag, value in snapshots[0] if tag == 9] == expected
                assert hourglass == [int(bool(expected))]
                routes = [command for command, _ in replies if command in (12035, 10158, 10787)]
                assert routes == ([12035, 10158, 10787, 12035] if expected else [10158, 10787])
                assert [dict(scalar_fields(body))[690] for command, body in replies if command == 12035] == (
                    [1, 0] if expected else []
                )
            else:
                assert snapshots == []
                assert hourglass == []


def test_queued_timed_purchase_rechecks_end_inside_write_transaction(loopback, tmp_path):
    """Reject the order if its sale ends while waiting to acquire the writer.

    Args:
        loopback: Isolated test fixture.
        tmp_path: Directory for independent sale settings.
    """
    case = loopback
    path = tmp_path / "timed.toml"
    path.write_text(PROFILE.split("[scenario.profiles.limit_shop.offers.37]")[0] + TIME_STORE_OFFER)
    clock = SimpleNamespace(now=1599.75)
    with (
        patch.object(fixture.GlobalGameServer, "service_actions", return_value=None),
        session(case, partial(game_factory, path, clock), balance=300) as (web, client, _),
    ):
        fixture.assert_game_config(case, client, {587: 0, 690: 1})
        catalogue(case, client, 6, [38], [1], hourglass=True)
        fixture.assert_game_config(case, client, {587: 0, 690: 0})
        before = purchase_state(web)
        transaction = web.transaction

        @contextmanager
        def finish_wait(*, write=False):
            """Advance the world clock just after acquiring the write lock.

            Args:
                write: Whether a write lock is needed.

            Yields:
                Borrowed transaction.
            """
            with transaction(write=write) as database:
                if write:
                    clock.now = 1600
                yield database

        with patch.object(web, "transaction", finish_wait):
            order(client, 6, 38)
            assert practice_fixture.GlobalPracticeTest.replies(case, client) == []
        assert clock.now == 1600
        assert purchase_state(web) == before


@pytest.mark.parametrize("day_start,reset", [(None, 14400), ("07:30", 27000)])
def test_reenabled_timed_shop_refreshes_quota_at_the_next_world_day(loopback, tmp_path, day_start, reset):
    """Preserve today's exhausted quota across disabling and reset it on the next world day.

    Args:
        loopback: Isolated test fixture.
        tmp_path: Directory for independent sale settings.
        day_start: Optional authored daily reset time.
        reset: Expected day boundary in Unix seconds.
    """
    case = loopback
    path = tmp_path / "timed.toml"
    profile = PROFILE.split("[scenario.profiles.limit_shop.offers.37]")[0] + TIME_STORE_OFFER.replace(
        "expires_at = 1600", "expires_at = 40000"
    )
    path.write_text(profile)
    clock = SimpleNamespace(now=reset - 2)
    running = SimpleNamespace(game=None)
    service = fixture.GlobalGameServer.service_actions

    def factory(world, *args, **kwargs):
        """Capture the configured listener so its normal periodic tick can be driven.

        Args:
            world: Local test world.
            *args: Listener arguments.
            **kwargs: Listener options.

        Returns:
            Live listener with the selected catalogue.
        """
        world.settings.game.day_start = day_start
        running.game = game_factory(path, clock, world, *args, **kwargs)
        return running.game

    with patch.object(fixture.GlobalGameServer, "service_actions", return_value=None):
        with session(case, factory, balance=300) as (web, client, role):
            fixture.assert_game_config(case, client, {587: 0, 690: 1})
            catalogue(case, client, 6, [38], [1], hourglass=True)
            fixture.assert_game_config(case, client, {587: 0, 690: 0})
            order(client, 6, 38)
            case.take_body(client, 10408)
            assert case.take(client, 12432)[51] == 202
            fixture.assert_game_config(case, client, {587: 0, 690: 1})
            catalogue(case, client, 6, [38], [0], bought=True, hourglass=True)
            fixture.assert_game_config(case, client, {587: 0, 690: 0})
            committed = purchase_state(web)
        path.write_text(profile.replace("version = 6", "version = 6\nenabled = false"))
        with session(case, factory, role=role) as (web, client, _):
            case.flush_commands(client)
            order(client, 6, 38)
            assert practice_fixture.GlobalPracticeTest.replies(case, client) == []
            assert purchase_state(web) == committed
        path.write_text(profile)
        clock.now = reset - 1
        with session(case, factory, role=role, balance=202) as (web, client, _):
            fixture.assert_game_config(case, client, {587: 0, 690: 1})
            catalogue(case, client, 6, [38], [0], hourglass=True)
            fixture.assert_game_config(case, client, {587: 0, 690: 0})
            order(client, 6, 38)
            assert practice_fixture.GlobalPracticeTest.replies(case, client) == []
            assert purchase_state(web) == committed
            clock.now = reset
            running.game.next_heartbeat = 0
            with calendar(web.settings.game):
                service(running.game)
            packets = practice_fixture.GlobalPracticeTest.replies(case, client)
            (snapshot,) = [list(scalar_fields(body)) for command, body in packets if command == 10158]
            assert [value for tag, value in snapshot if tag == 7] == [1]
            assert [dict(scalar_fields(body))[6] for command, body in packets if command == 10787] == [1]
            clock.now += 1
            running.game.next_heartbeat = 0
            with calendar(web.settings.game):
                service(running.game)
            packets = practice_fixture.GlobalPracticeTest.replies(case, client)
            assert not any(command in (10158, 10787) for command, _ in packets)
            order(client, 6, 38)
            case.take_body(client, 10408)
            assert case.take(client, 12432)[51] == 104
            fixture.assert_game_config(case, client, {587: 0, 690: 1})
            catalogue(case, client, 6, [38], [0], bought=True, hourglass=True)
            fixture.assert_game_config(case, client, {587: 0, 690: 0})
            assert purchase_state(web) == ([(104,)], [(4950, 2)], [(38, 1)])
            with closing(web.connect()) as database:
                assert tuple(database.execute("SELECT day, quantity FROM global_limit_shop_purchases").fetchone()) == (
                    0,
                    1,
                )
