"""Play all four daily rotations on a synthetic, continuously grounded NPC circuit."""

import struct
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
import test_compile_quest_trade_plan as fixture
from test_compile_quest_trade_plan import inputs as inputs

from pwm.api.local_world import LocalWorldServer
from pwm.config.mission_trade_cycle import TradeCycle
from pwm.db import mission_periods
from pwm.db.wallet import wallet_balance
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_inventory import BagItem, BagProfile, add_items, consume_item_stack, load_bag
from pwm.game.global_shop import MAX_BALANCE, SILVER_COIN, save_wallet_balance
from pwm.game.mission_trade import TradeOffice
from pwm.game.navigation import PoleGrid

ACCOUNT = "courier"
STATS = {"1:0": {"max_hp": 100, "max_mp": 50, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}}
EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)
POINTS = [(i + 0.25, 2.5, 0.25) for i in range(10)]


@pytest.fixture
def cycle(inputs):
    """Compile a local family with a level-one gate, ten contacts and ten distinct tokens."""
    for variant in inputs[1].values():
        variant["activity"]["minimum_level"] = 1
        for step in variant["steps"]:
            for name in ("giver", "recipient"):
                contact = step[name]
                contact.update(scene_id=4, position=list(POINTS[contact["npc_id"] - 500]), radius=0.25)
    plan = fixture.compile_plan(inputs)
    return TradeCycle.model_validate(plan.model_dump(include=set(TradeCycle.model_fields)))


@contextmanager
def serve(path, cycle, day=0, *, slots=1):
    """Open or restart an isolated world on the selected UTC day."""
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 10.0, 0.5, 10.0, 20, 1)
    scene = Scene(
        4,
        POINTS[0],
        ground=PoleGrid(header + struct.pack("<IBBHH", 0, 1, 0, 250, 200) * 20),
        require_ground_contact=True,
        npcs=tuple(SceneNpc(600 + i, 500 + i, p, 1, 1) for i, p in enumerate(POINTS)),
    )
    bag = BagProfile(slots, {k: BagItem(1, True) for k in range(501, 511)})
    with LocalWorldServer(path, port=0, accounts={ACCOUNT: "x" * 32}) as server:
        server.clock = lambda: (EPOCH + timedelta(days=day)).timestamp()
        with GlobalGameServer(
            server, port=0, scene=scene, send_mask=b"local", bag=bag, starting_stats=STATS, mail=[]
        ) as game:
            yield TradeOffice(game, cycle)


def status(office, role):
    """Read the actual stored item, coins and attempt together."""
    with office.game.world.transaction() as database:
        return (
            load_bag(database, role),
            wallet_balance(database, role, SILVER_COIN, 0),
            mission_periods.latest(database, role, office.cycle.statistics_id),
        )


def walk(office, role, src, dst):
    """Follow actual connected ground with a checked final step to each actor."""
    game = office.game
    scene = game.scenes[4]
    step = 1 if dst > src else -1
    for i in range(src, dst, step):
        assert game.save_position(
            ACCOUNT, role, POINTS[i + step], scene=scene, ground_profile=scene.ground_profile, move_from=POINTS[i]
        )


@pytest.mark.parametrize("day,root", list(enumerate((31, 51, 71, 91))))
def test_one_complete_rotation_across_midnight_and_restart(tmp_path, cycle, day, root):
    """Keep the original day, consume exact GUIDs and never replay payment."""
    path = tmp_path / "loop.db"
    with serve(path, cycle, day) as office:
        role = office.game.create_role(ACCOUNT, "Courier", {2: 0, 3: 1}, [])["id"]
        assert not office.begin("other", role, root, 600)
        assert not office.begin(ACCOUNT, role, root + 1, 600)
        assert not office.begin(ACCOUNT, role, root, 601)
        assert office.begin(ACCOUNT, role, root, 600)
        assert not office.begin(ACCOUNT, role, root, 600)
        items, coins, state = status(office, role)
        assert coins == 0 and items[0].guid == state.token_guid and items[0].bound
        assert not office.report(ACCOUNT, role, root, 601, state.token_guid)
        walk(office, role, 0, 1)
        assert not office.report(ACCOUNT, role, root, 601, state.token_guid + 1)
        assert office.report(ACCOUNT, role, root, 601, state.token_guid)
        assert not office.report(ACCOUNT, role, root, 601, state.token_guid)
    with serve(path, cycle, day + 1) as office:
        next_root = (31, 51, 71, 91)[(day + 1) % 4]
        assert not office.begin(ACCOUNT, role, next_root, 600)
        for i in range(1, 10):
            items, coins, state = status(office, role)
            assert coins == 6 * i and items[0].guid == state.token_guid and items[0].item_id == 501 + i
            assert state.start_day == (EPOCH + timedelta(days=day)).date()
            dst = (i + 1) % 10
            walk(office, role, i, dst)
            assert office.report(ACCOUNT, role, root + i, 600 + dst, state.token_guid)
            assert not office.report(ACCOUNT, role, root + i, 600 + dst, state.token_guid)
        items, coins, state = status(office, role)
        assert not items and coins == 62 and state.next_mission_id is None and state.token_guid is None
        assert office.game.role(ACCOUNT, role)["experience"] == 41
        assert office.begin(ACCOUNT, role, next_root, 600)
        assert not office.begin(ACCOUNT, role, next_root, 600)


@pytest.mark.parametrize("invalid", [True, 1.0, "1", None, 0, -1])
def test_exchange_only_accepts_exact_positive_role_ids(tmp_path, cycle, invalid):
    """Do not resolve other scalar values to an existing role during a transaction.

    Args:
        tmp_path: Isolated world directory.
        cycle: Tested merchant rotation.
        invalid: Malformed role identifier.
    """
    with serve(tmp_path / "role.db", cycle) as office:
        role = office.game.create_role(ACCOUNT, "Courier", {2: 0, 3: 1}, [])["id"]
        before = status(office, role)
        assert not office.begin(ACCOUNT, invalid, 31, 600)
        assert status(office, role) == before
        assert office.begin(ACCOUNT, role, 31, 600)
        walk(office, role, 0, 1)
        receipt = status(office, role)
        assert not office.report(ACCOUNT, invalid, 31, 601, receipt[2].token_guid)
        assert status(office, role) == receipt


def test_mismatched_rotation_epoch_never_pays_an_open_step(tmp_path, cycle):
    """Pause an open exchange after a schedule change without losing its original terms.

    Args:
        tmp_path: Isolated persistent world directory.
        cycle: Validated daily schedule.
    """
    path = tmp_path / "schedule.db"
    with serve(path, cycle) as office:
        role = office.game.create_role(ACCOUNT, "Courier", {2: 0, 3: 1}, [])["id"]
        assert office.begin(ACCOUNT, role, 31, 600)
        walk(office, role, 0, 1)
        initial = status(office, role)
    edited = cycle.model_copy(deep=True)
    edited.policy.epoch_utc += timedelta(days=1)
    with serve(path, edited, 1) as office:
        assert not office.report(ACCOUNT, role, 31, 601, initial[2].token_guid)
        assert status(office, role) == initial
        assert office.game.role(ACCOUNT, role)["experience"] == 0
    with serve(path, cycle, 1) as office:
        assert office.report(ACCOUNT, role, 31, 601, initial[2].token_guid)


@pytest.mark.parametrize("failure", ["receipt", "grant", "payout", "overflow"])
def test_failed_exchange_never_destroys_or_replaces_the_token(tmp_path, cycle, monkeypatch, failure):
    """Keep the original GUID, receipt, balance and progress together on failure."""
    with serve(tmp_path / "fault.db", cycle) as office:
        role = office.game.create_role(ACCOUNT, "Courier", {2: 0, 3: 1}, [])["id"]
        assert office.begin(ACCOUNT, role, 31, 600)
        walk(office, role, 0, 1)
        if failure == "receipt":
            monkeypatch.setattr(mission_periods, "advance", lambda *_: False)
        elif failure == "grant":
            monkeypatch.setattr("pwm.game.mission_trade.add_items", lambda *a, **kw: None)
        elif failure == "overflow":
            with office.game.world.transaction(write=True) as db:
                save_wallet_balance(db, role, SILVER_COIN, MAX_BALANCE)
        before = status(office, role)
        guid = before[2].token_guid
        if failure == "payout":

            def unavailable(*args):
                """Fail after both receipt and silver have been written."""
                raise ValueError("unavailable progression")

            monkeypatch.setattr(office.game, "credit_experience", unavailable)
            with pytest.raises(ValueError, match="unavailable progression"):
                office.report(ACCOUNT, role, 31, 601, guid)
        else:
            assert not office.report(ACCOUNT, role, 31, 601, guid)
        assert status(office, role) == before
        assert office.game.role(ACCOUNT, role)["experience"] == 0


def test_full_bag_and_identical_token_do_not_bypass_the_daily_receipt(tmp_path, cycle):
    """Fail closed for a full backpack or an unissued replacement token."""
    with serve(tmp_path / "full.db", cycle) as office:
        role = office.game.create_role(ACCOUNT, "Courier", {2: 0, 3: 1}, [])["id"]
        with office.game.world.transaction(write=True) as db:
            occupied = add_items(db, role, office.game.bag, 501, 1)[0]
        assert not office.begin(ACCOUNT, role, 31, 600)
        assert status(office, role)[2] is None
        with office.game.world.transaction(write=True) as db:
            consume_item_stack(db, role, 0, occupied, 1)
        assert office.begin(ACCOUNT, role, 31, 600)
        walk(office, role, 0, 1)
        original = status(office, role)[0][0]
        with office.game.world.transaction(write=True) as db:
            consume_item_stack(db, role, 0, original, 1)
            substituted = add_items(db, role, office.game.bag, 501, 1)[0]
        assert substituted.guid != original.guid
        for token in [substituted, original]:
            assert not office.report(ACCOUNT, role, 31, 601, token.guid)
        assert status(office, role)[:2] == ({0: substituted}, 0)


def test_double_submit_only_pays_for_one_saved_step(tmp_path, cycle):
    """Race two submissions through distinct database transactions."""
    with serve(tmp_path / "race.db", cycle) as office, ThreadPoolExecutor(2) as pool:
        role = office.game.create_role(ACCOUNT, "Courier", {2: 0, 3: 1}, [])["id"]
        assert office.begin(ACCOUNT, role, 31, 600)
        guid = status(office, role)[2].token_guid
        walk(office, role, 0, 1)
        futures = [pool.submit(office.report, ACCOUNT, role, 31, 601, guid) for _ in range(2)]
        assert sorted(f.result() for f in futures) == [False, True]
        assert status(office, role)[1] == 6
        assert office.game.role(ACCOUNT, role)["experience"] == 4
