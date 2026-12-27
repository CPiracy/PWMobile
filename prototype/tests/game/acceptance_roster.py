"""Prepare one disposable integration roster and verify its next actions after a restart."""

import secrets

import test_global_game as fixture
from acceptance_fate_apk import prepare_fate_account
from acceptance_profile import load_profile, serve_profile
from acceptance_trade import bag_stack, enter, exchange, rows
from protocol.fixture_fields import integer, scalar_fields

from pwm.api.local_world import LocalWorldServer
from pwm.db import missions, practice, roles
from pwm.game import global_auction as auction
from pwm.game import global_heavenfall as tower
from pwm.game import global_phoenix as phoenix
from pwm.game import global_practice as cultivation
from pwm.game import local_auction_bid as ledger
from pwm.game import local_guild
from pwm.game.global_inventory import MAX_BAG_GUID, load_bag
from pwm.game.global_missions import MISSION_LIST, WAIT_ENTER_COPY_SCENE, MissionSyncList
from pwm.game.global_shop import SILVER_COIN, save_wallet_balance, wallet_balance
from pwm.protocol import global_market_wire as market_wire

ACCOUNTS = ("local", "second", "third", "fourth", "fifth", "sixth")
DISCARD_CONTROLS = {85: 1, 1021: 2, 1105: 1, 6000: 2}


def place(game, account, name, profession, level, scene, point):
    """Create one synthetic role on a supported surface.

    Args:
        game: Running game listener.
        account: Owner of the new role.
        name: Distinct name for the character selector.
        profession: Supported character profession.
        level: Test level for the selected action.
        scene: Loaded destination scene.
        point: Grounded position in that scene.

    Returns:
        ID assigned by the server.
    """
    assert scene.accepts_entry_position(point, scene.ground_profile)
    role = game.create_role(account, name, {2: 0, 3: profession}, [])["id"]
    with game.world.transaction(write=True) as db:
        roles.save_stats(db, role, level=level)
        assert roles.update_role_position(db, account, role, point, scene, scene.ground_profile)
    return role


def prepare_tower(game, owner, key):
    """Keep one unaccepted tower quest and one ready to enter the first floor.

    Args:
        game: Game listener configured with the Ascend chain.
        owner: Account of the role with the accepted mission.
        key: Temporary key for that account.

    Returns:
        Characters waiting at the initial dialogue and first floor entrance.
    """
    city = game.scenes[game.scenes[tower.SCENE].exit_to]
    level = max(game.activeness.minimum_level, tower.MIN_LEVEL)
    start = place(game, "fifth", "AscendStart", 1, level, city, city.spawn)
    role = place(game, owner, "AscendReady", 1, level, city, city.spawn)
    with enter(fixture.GlobalGameTest(), game.world, game, key, role, city.class_id) as (client, _):
        assert rows(exchange(client, 11257, integer(1, 299)), 10482)
    return start, role


def check_tower(game, accounts, start, ready, primary):
    """Verify both sides of the Ascend dialogue after reopening the world.

    Args:
        game: Restarted game listener.
        accounts: Temporary keys on the restarted server.
        start: Role with no acceptance record.
        ready: Role admitted to the tower with its first attempt unspent.
        primary: Owner of the role ready for the first floor.
    """
    city = game.scenes[tower.SCENE].exit_to
    for owner, role in (("fifth", start), (primary, ready)):
        with enter(fixture.GlobalGameTest(), game.world, game, accounts[owner], role, city) as (_, entry):
            assert rows(entry, tower.SYNC) == [{1: tower.FIRST_FLOOR, 2: tower.DAILY_ATTEMPTS}]
            listing = MissionSyncList.FromString(dict(entry)[MISSION_LIST])
            stages = [row.targets[0].state for row in listing.missions if row.mission_id == 299]
            assert stages == ([WAIT_ENTER_COPY_SCENE] if role == ready else [])
            with game.world.transaction() as db:
                assert missions.mission_stage(db, role, 299) == (missions.ACCEPTED if role == ready else None)


def buy_ranks(game, client, role):
    """Train a Blademaster through the ordinary rank requests before the first breakthrough.

    Args:
        game: Game listener supplying the ordered Practice nodes.
        client: Connected owner of the prepared role.
        role: Character promoted to the breakthrough threshold.
    """
    with game.world.transaction(write=True) as db:
        roles.save_stats(db, role, level=179)
    for node in game.practice.values():
        if node.profession != 4:
            continue
        for rank in range(1, node.max_rank + 1):
            packets = exchange(client, cultivation.UPGRADE_REQUEST, integer(1, node.node_id))
            assert rows(packets, cultivation.UPGRADE_RESPONSE) == [{1: node.node_id, 2: rank}]


def prepare_practice(game, account, key, *, advanced):
    """Leave a Blademaster one action before the first rank or the first breakthrough.

    Args:
        game: Game listener with the complete Practice profile.
        account: Synthetic owner.
        key: Key used for native role selection.
        advanced: Buy all ranks before handing the role to the operator.

    Returns:
        The saved Blademaster ID.
    """
    scene = game.scenes[11]
    name = "ChargeReady" if advanced else "PracticeReady"
    role = place(game, account, name, 4, 9, scene, game.missions[2273].npc.area.position)
    with game.world.transaction(write=True) as db:
        for parent in (338, 1959, 2002):
            assert missions.accept(db, role, parent, missions.TURNED_IN, None)
        save_wallet_balance(db, role, SILVER_COIN, 5000)
    assert game.grant_item(account, role, 2075, 5)
    with enter(fixture.GlobalGameTest(), game.world, game, key, role, scene.class_id) as (client, _):
        exchange(client, 11841, integer(1, scene.intro_cutscene))
        for mission in (2273, 2274, 4212) if advanced else (2273, 2274):
            if mission == 4212:
                buy_ranks(game, client, role)
            request = integer(1, mission)
            assert rows(exchange(client, 11257, request), 10482)
            assert rows(exchange(client, 12895, request), 12550) == [{1: mission, 2: 1}]
    return role


def check_practice(game, role, *, advanced):
    """Check durable admission, ranks and unspent pills for a prepared Blademaster.

    Args:
        game: Restarted listener with the original profile.
        role: Character being checked.
        advanced: Expect the complete rank tree and breakthrough admission.
    """
    with game.world.transaction() as db:
        assert missions.mission_stage(db, role, 2274) == missions.TURNED_IN
        assert missions.mission_stage(db, role, 4212) == (missions.TURNED_IN if advanced else None)
        learned = practice.learned_nodes(db, role)
        assert (len(learned), sum(learned.values())) == ((79, 261) if advanced else (0, 0))
        assert not practice.opened(db, role, 17)
        assert wallet_balance(db, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN]) == (242 if advanced else 5000)
        assert sum(stack.quantity for stack in load_bag(db, role).values() if stack.item_id == 2075) == 5


def prepare_bids(game, deadline):
    """Reserve one item in each auction tab and leave stock for direct listings.

    Args:
        game: Game listener configured with both synthetic auctions.
        deadline: Expiration shared with the Phoenix session.

    Returns:
        Seller, member and outsider role IDs, followed by the two client lot IDs.
    """
    web = game.world
    scene = game.scenes[game.market.scene_class]
    people = (("second", "Seller"), ("third", "Member"), ("fourth", "Visitor"))
    seller, member, visitor = (place(game, owner, name, 9, 199, scene, scene.spawn) for owner, name in people)
    assert game.market.seller_quotas[seller] == 60
    now = int(web.clock())
    with web.transaction(write=True) as db:
        local_guild.create(db, seller, "Bid Hall", clock=lambda: now - 86_520)
        guild = local_guild.membership(db, seller)
        local_guild.invite(db, guild, "second", member)
        local_guild.accept(db, member, guild["id"], clock=lambda: now - 86_520)
    (item,) = game.auction.items
    (market_item,) = game.market.catalog.items
    assert game.grant_item("second", seller, item, 4)
    assert game.grant_item("second", seller, market_item, 2)
    lots = [
        ledger.create_bid_lot(
            web.account_store,
            seller,
            deadline,
            lambda: now - 120,
            bag=game.bag,
            item_guid=bag_stack(web, seller, item).guid,
            guild_only=private,
        )
        for private in (False, True)
    ]
    return seller, member, visitor, ledger.WORLD_BID_GUID_BASE + lots[0], MAX_BAG_GUID + lots[1]


def check_bids(game, accounts, bids):
    """Read both listings without making the first bid on either one.

    Args:
        game: Restarted game listener.
        accounts: Temporary local account keys.
        bids: Roles and wire IDs returned by prepare_bids.
    """
    seller, member, visitor, public, private = bids
    case = fixture.GlobalGameTest()
    web = game.world
    scene = game.market.scene_class
    (item,) = game.auction.items
    (market_item,) = game.market.catalog.items
    assert bag_stack(web, seller, item).quantity == bag_stack(web, seller, market_item).quantity == 2
    with enter(case, web, game, accounts["second"], seller, scene) as (_, entry):
        assert rows(entry, market_wire.MY_MARKET_INFO)[0][6] == 60
    with enter(case, web, game, accounts["third"], member, scene) as (client, _):
        look = integer(1, 0) + integer(2, auction.BIDDING_VIEW) + integer(4, 100)
        (page,) = rows(exchange(client, auction.LOOK, look), auction.LOOK_RESULT)
        assert page[19] == 1 and dict(scalar_fields(page[18]))[1] == public
        reply = exchange(client, auction.GUILD_INFO_REQUEST, integer(1, auction.GUILD_WAR_ACTIVITY))
        (listing,) = rows(reply, auction.GUILD_INFO_RESULT)
        row = dict(scalar_fields(listing[2]))
        assert (row[1], row[2]) == (private, auction.BIDDING_STATE)
    with enter(case, web, game, accounts["fourth"], visitor, scene) as (client, _):
        reply = exchange(client, auction.GUILD_INFO_REQUEST, integer(1, auction.GUILD_WAR_ACTIVITY))
        assert all(2 not in row for row in rows(reply, auction.GUILD_INFO_RESULT))
    with web.transaction() as db:
        assert local_guild.membership(db, visitor) is None
        for participant in (seller, member, visitor):
            assert wallet_balance(db, participant, ledger.BID_CREDIT_CURRENCY, game.test_bid_credits) == 100


def prepare_roster(profile, database, *, passwords=None):
    """Build and recheck all fifteen roles before choosing a sign-in method.

    The diagnostic default name is reserved by the password API. Choose the
    permanent first owner before creating any role so no ownership migrates.

    Args:
        profile: The eight-layer acceptance world.
        database: New SQLite path in the disposable test directory.
        passwords: Optional HTTPS owners and their private lab passwords.

    Raises:
        FileExistsError: The destination already exists.
        ValueError: A new client account cannot be registered.
    """
    if database.exists():
        raise FileExistsError(database)
    assert profile[3]["test_guild_auction_membership_24h"] and profile[3]["test_guild_auction"]
    primary = "local" if passwords is None else "first"
    owners = (primary, *ACCOUNTS[1:])
    if passwords is None:
        accounts = keys = {name: secrets.token_urlsafe(32) for name in owners}
    else:
        keys = None
        accounts = {name: {"account_id": name, "password": secret} for name, secret in passwords.items()}
        with LocalWorldServer(database, port=0, allow_registration=True) as web:
            for name, secret in passwords.items():
                if not web.create_account(name, secret):
                    raise ValueError(f"Could not register the disposable account {name}")

    with serve_profile(profile, database, keys) as (_, game):
        assert not game.recharge_catalog and game.test_recharges is None
        deadline = game.scenes[phoenix.DESTINATION].copy_deadline
        bids = prepare_bids(game, deadline)
        start, ready = prepare_tower(game, primary, accounts[primary])
        first = prepare_practice(game, primary, accounts[primary], advanced=False)
        charge = prepare_practice(game, "second", accounts["second"], advanced=True)
        source = game.scenes[phoenix.SOURCE]
        origins = {}
        for index, account in enumerate(owners, 1):
            point = (round(source.spawn[0] + index * 0.25, 2), *source.spawn[1:])
            role = place(game, account, f"Phoenix{index}", 4, 15, source, point)
            origins[account] = role, point
        discard = game.create_role("sixth", "DiscardReady", {2: 0, 3: 9}, [])["id"]
        for item, quantity in DISCARD_CONTROLS.items():
            assert game.grant_item("sixth", discard, item, quantity)
    fate = prepare_fate_account(profile, database, keys, owner=primary, login=accounts[primary])

    if keys is not None:
        accounts = keys = {name: secrets.token_urlsafe(32) for name in owners}
    case = fixture.GlobalGameTest()
    with serve_profile(profile, database, keys) as (web, game):
        check_tower(game, accounts, start, ready, primary)
        for account, role in ((primary, first), ("second", charge)):
            with enter(case, web, game, accounts[account], role, 11):
                check_practice(game, role, advanced=role == charge)
        with enter(case, web, game, accounts[primary], fate, 11) as (_, entry):
            assert rows(entry, 10525)[0][5] == 0
        with enter(case, web, game, accounts["sixth"], discard, 592):
            for item, quantity in DISCARD_CONTROLS.items():
                stack = bag_stack(web, discard, item)
                assert stack.bound and stack.quantity == quantity
                assert game.bag.items[item].discardable == (item in (85, 1021))
        for account, (role, point) in origins.items():
            with enter(case, web, game, accounts[account], role, phoenix.SOURCE):
                saved = game.role(account, role)
                assert tuple(saved[axis] for axis in "xyz") == point
        check_bids(game, accounts, bids)
        assert deadline > web.clock()
    print(f"Restored integration database={database} expires={deadline}")


def test_prepare_roster(tmp_path):
    """Leave an isolated roster ready for diagnostic loopback sessions.

    Args:
        tmp_path: Private directory for the new integration database.
    """
    prepare_roster(load_profile(), tmp_path / "v01-playable.sqlite3")
