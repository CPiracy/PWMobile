"""Play all four daily rotations on a synthetic, continuously grounded NPC circuit."""

import struct
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
import test_compile_quest_trade_plan as fixture
from quest_profile_balance import compare_profiles, profile_balance, recurring_offer, recurring_paths, target_histories
from quest_xp_supply import xp_profile_id
from test_compile_quest_trade_plan import inputs as inputs

from pwm.api.local_world import LocalWorldServer
from pwm.config.mission_trade_cycle import TradeCycle, TradePrerequisite
from pwm.db import mission_periods
from pwm.db.wallet import wallet_balance
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_inventory import BagItem, BagProfile, add_items, consume_item_stack, load_bag
from pwm.game.global_missions import MissionProfile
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


@pytest.mark.parametrize("minimum", [1, 25])
def test_recurring_budget_separates_rotations_from_one_time_experience(cycle, minimum):
    """Keep moved quest IDs and their independent admission visible in profile comparisons."""
    cycle.activity.minimum_level = minimum
    quest = MissionProfile(4, 1, None, None, None, 2, None)
    terminal = cycle.variants[0].steps[-1].mission_id
    ordinary = {
        mission_id: MissionProfile(4, mission_id, None, None, None, 1, None) for mission_id in cycle.mission_ids
    }
    before_followup = MissionProfile(4, 2, None, None, None, 100, terminal)
    gate = TradePrerequisite(family_id=cycle.statistics_id, mission_id=terminal)
    after_followup = MissionProfile(4, 2, None, None, None, 100, None, trade_prerequisite=gate)
    settings = {"starting_stats": STATS}
    recurring = settings | {"mission_trade": cycle}
    before = profile_balance(ordinary | {1: quest, 2: before_followup}, settings)
    current = {1: quest, 2: after_followup}
    after = profile_balance(current, recurring)
    budget = after["recurring_trade"]

    assert after["models"]["1:0"]["quest_xp_bound"]["experience"] == 2
    assert budget["models"]["1:0"]["admission"] == (
        "ordinary_xp_possible" if minimum == 1 else "above_current_level_cap"
    )
    assert budget["max_daily_starts"] == budget["max_active_chains"] == 1
    assert budget["consecutive_completed_days"] == 4
    assert budget["full_rotation_experience"] == 164
    assert budget["full_rotation_silver"] == 248
    followup = target_histories(current, after["models"], (2,))["models"]["1:0"][2]
    assert followup == {"reason": "unresolved_parent", "unresolved_parents": [terminal]}
    comparison = compare_profiles(before, after)
    assert comparison["removed_missions"] == comparison["added_missions"] == []
    assert comparison["moved_to_recurring"] == sorted(cycle.mission_ids)
    primary = Scene(4, (0, 0, 0))
    assert xp_profile_id(primary, settings) != xp_profile_id(primary, recurring)


def test_calendar_receipt_is_not_an_absent_mission_or_free_gate(cycle):
    """Distinguish a known terminal trade payment from ordinary and unrelated parents."""
    variant = cycle.variants[0]
    terminal = variant.steps[-1].mission_id
    gate = TradePrerequisite(family_id=cycle.statistics_id, mission_id=terminal)
    missions = {
        801: MissionProfile(6, 801, None, None, None, 2, None, trade_prerequisite=gate),
        802: MissionProfile(6, 802, None, None, None, 3, 801),
        803: MissionProfile(6, 803, None, None, None, 5, 879),
    }
    models = {"1:0": {"quest_xp_bound": {"level": 1}, "experience_thresholds": {1: 0}}}
    audit = target_histories(missions, models, missions, trade_cycle=cycle)["models"]["1:0"]
    for key in (801, 802):
        row = audit[key]
        assert row["reason"] == "recurring_receipt_required"
        assert not row.get("unresolved_parents")
        evidence = row["recurring_predecessors"][terminal]
        assert evidence["family_id"] == cycle.statistics_id
        assert evidence["turn_ins"] == [step.mission_id for step in variant.steps]
        assert "turn_ins" not in row
    assert audit[803] == {"reason": "unresolved_parent", "unresolved_parents": [879]}
    saved = {"1:0": {"stages": {}, "paid_trade_steps": [[cycle.statistics_id, terminal]]}}
    unlocked = target_histories(missions, models, (802,), trade_cycle=cycle, saved_states=saved)["models"]["1:0"][802]
    assert unlocked["turn_ins"] == [801, 802]
    assert unlocked["resource_estimate"]["experience"] == 5


@contextmanager
def serve(path, cycle, day=0, *, slots=1, clock=None, settings=None, quest=None):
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
    options = dict(quest=quest, mission_trade=cycle) if settings is not None else {}
    with LocalWorldServer(path, port=0, accounts={ACCOUNT: "x" * 32}, settings=settings) as server:
        server.clock = clock or (lambda: (EPOCH + timedelta(days=day)).timestamp())
        with server.transaction(write=True) as startup_database:
            game = GlobalGameServer(
                server,
                port=0,
                scene=scene,
                send_mask=b"local",
                bag=bag,
                starting_stats=STATS,
                mail=[],
                startup_database=startup_database,
                **options,
            )
        with game:
            yield (game.trade_office or game) if settings is not None else TradeOffice(game, cycle)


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


def test_native_trade_accepts_and_reports_rotated_root(tmp_path, cycle):
    """Issue and exchange a daily token through ordinary quest requests."""
    import test_global_game as wire
    from listeners import running_listeners
    from loopback_client import integer, position
    from protocol.fixture_fields import scalar_fields
    from test_read_message_quest import acknowledge, packets_through_heartbeat, request_result

    from pwm.config.models import Settings
    from pwm.game.global_game import MOVE, SYNC_ATTRIBUTES
    from pwm.game.global_missions import MISSION_ACCEPT, MISSION_ACCEPT_RESULT, MISSION_COMMIT, MISSION_COMMIT_RESULT
    from pwm.game.global_shop import WALLET_FIELDS
    from pwm.protocol.global_wire import LOGIN_RESULT

    case = wire.GlobalGameTest()
    with serve(tmp_path / "native-trade.db", cycle, settings=Settings()) as office:
        game = office.game
        game.world.game = game
        game.send_mask = wire.SERVER_MASK
        with (
            running_listeners(game.world, game),
            case.connect(game, case.ticket(game.world, "x" * 32)[1]) as client,
        ):
            case.take(client, LOGIN_RESULT)
            role = case.create(client, "NativeCourier")
            case.read_scene(client, role, class_id=4, config={587: 0, 2147: 1})
            acknowledge(client)
            root = cycle.variants[0].root_mission_id
            assert request_result(client, MISSION_ACCEPT, root, MISSION_ACCEPT_RESULT)[2] == 1
            items, silver, state = status(office, role)
            assert state.next_mission_id == root and items[0].guid == state.token_guid
            assert silver == 0
            assert request_result(client, MISSION_COMMIT, root, MISSION_COMMIT_RESULT)[2] == 0
            assert status(office, role) == (items, silver, state)
            client.send(MOVE, position(POINTS[1]))
            packets_through_heartbeat(client)
            assert game.role(ACCOUNT, role)["x"] == POINTS[1][0]
            client.send(MISSION_COMMIT, integer(1, root))
            packets = packets_through_heartbeat(client)
            results = [dict(scalar_fields(body)) for opcode, body in packets if opcode == MISSION_COMMIT_RESULT]
            assert results == [{1: root, 2: 1}]
            bags = [dict(scalar_fields(body)) for opcode, body in packets if opcode == 10408]
            assert len(bags) == 1 and bags[0][2] == 0 and dict(scalar_fields(bags[0][3]))[1] == 502
            currency = WALLET_FIELDS[SILVER_COIN]
            wallets = [dict(scalar_fields(body)) for opcode, body in packets if opcode == SYNC_ATTRIBUTES]
            assert [update[currency] for update in wallets if currency in update] == [6]
            after = status(office, role)
            assert after[1] == 6 and after[2].next_mission_id == root + 1
            assert after[0][0].guid == after[2].token_guid != state.token_guid
            assert request_result(client, MISSION_COMMIT, root, MISSION_COMMIT_RESULT)[2] == 0
            assert status(office, role) == after


def test_native_trade_resumes_across_configured_world_boundary(tmp_path, cycle):
    """Keep the original attempt across restart, then start the newly selected root."""
    import test_global_game as wire
    import tomlkit
    from attach_quest_dialogues import load_profile, toml_values
    from listeners import running_listeners
    from loopback_client import integer, position
    from test_read_message_quest import packets_through_heartbeat, request_result

    from pwm.config.documents import ConfigFiles
    from pwm.game.global_game import ENTER_SCENE_OK, MOVE
    from pwm.game.global_missions import (
        MISSION_ACCEPT,
        MISSION_ACCEPT_RESULT,
        MISSION_COMMIT,
        MISSION_COMMIT_RESULT,
        MISSION_LIST,
        MissionSyncList,
    )
    from pwm.protocol.global_wire import LOGIN_RESULT

    definition = cycle.model_dump()
    definition["policy"]["calendar"] = "world_day"
    (tmp_path / "send-mask.bin").write_bytes(wire.SERVER_MASK)
    profile = tmp_path / "paperclip.toml"
    profile.write_text(
        tomlkit.dumps(
            toml_values(
                {
                    "game": {"day_start": "04:00"},
                    "scenario": {
                        "inputs": {"send_mask_file": "send-mask.bin"},
                        "profiles": {"scene": {"class_id": 4, "spawn": list(POINTS[0])}, "mission_trade": definition},
                    },
                }
            )
        ),
        encoding="utf-8",
    )
    settings = ConfigFiles.load([profile]).model
    _, _, launch = load_profile([profile])
    cycle = launch["mission_trade"]
    clock = [EPOCH + timedelta(days=1, hours=3, minutes=59, seconds=59)]
    case = wire.GlobalGameTest()
    root = cycle.variants[0].root_mission_id
    next_root = cycle.variants[1].root_mission_id
    contact = {"data_id": 500, "position": list(POINTS[0]), "radius": 0.25}
    ordinary = {
        "mission_id": 20,
        "scene_class": 4,
        "npc": contact,
        "turn_in_npc": contact,
        "action": {"complete_on_accept": True},
        "silver": 3,
    }

    @contextmanager
    def connect():
        """Start the configured server on a shared test database and connect a client."""
        with serve(
            tmp_path / "world-calendar.db",
            cycle,
            clock=lambda: clock[0].timestamp(),
            settings=settings,
            quest=[ordinary],
        ) as office:
            game = office.game
            game.world.game = game
            game.send_mask = wire.SERVER_MASK
            with (
                running_listeners(game.world, game),
                case.connect(game, case.ticket(game.world, "x" * 32)[1]) as client,
            ):
                case.take(client, LOGIN_RESULT)
                yield office, client

    def move(client, index):
        """Send a grounded movement and wait until the game applies it."""
        client.send(MOVE, position(POINTS[index]))
        packets_through_heartbeat(client)

    with connect() as (office, client):
        role = case.create(client, "CalendarCourier")
        case.read_scene(client, role, class_id=4, config={587: 0, 2147: 1})
        client.send(ENTER_SCENE_OK, integer(1, 1))
        packets_through_heartbeat(client)
        assert request_result(client, MISSION_ACCEPT, ordinary["mission_id"], MISSION_ACCEPT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, ordinary["mission_id"], MISSION_COMMIT_RESULT)[2] == 1
        assert request_result(client, MISSION_ACCEPT, next_root, MISSION_ACCEPT_RESULT)[2] == 0
        assert request_result(client, MISSION_ACCEPT, root, MISSION_ACCEPT_RESULT)[2] == 1
        assert status(office, role)[2].start_day == EPOCH.date()
        clock[0] += timedelta(seconds=1)
        assert request_result(client, MISSION_ACCEPT, next_root, MISSION_ACCEPT_RESULT)[2] == 0
        move(client, 1)
        assert request_result(client, MISSION_COMMIT, root, MISSION_COMMIT_RESULT)[2] == 1
        original = status(office, role)

    with connect() as (office, client):
        client.send(11271, integer(1, role))
        case.take(client, 12354)
        case.read_scene(client, role, class_id=4, config={587: 0, 2147: 1})
        client.send(ENTER_SCENE_OK, integer(1, 1))
        packets = packets_through_heartbeat(client)
        snapshots = [MissionSyncList.FromString(body) for opcode, body in packets if opcode == MISSION_LIST]
        assert [row.mission_id for row in snapshots[0].missions] == [root + 1]
        assert snapshots[0].done_flag[0] & (1 << ordinary["mission_id"])
        assert request_result(client, MISSION_COMMIT, root, MISSION_COMMIT_RESULT)[2] == 0
        assert status(office, role) == original
        for index, step in enumerate(cycle.variants[0].steps[1:], 2):
            for position_index in [index] if index < len(POINTS) else range(8, -1, -1):
                move(client, position_index)
            assert request_result(client, MISSION_COMMIT, step.mission_id, MISSION_COMMIT_RESULT)[2] == 1
        items, silver, state = status(office, role)
        assert not items and silver == 65 and state.next_mission_id is None and state.start_day == EPOCH.date()
        assert request_result(client, MISSION_ACCEPT, next_root, MISSION_ACCEPT_RESULT)[2] == 1
        assert request_result(client, MISSION_ACCEPT, next_root, MISSION_ACCEPT_RESULT)[2] == 0
        items, silver, state = status(office, role)
        assert state.start_day == clock[0].date() and state.root_mission_id == next_root
        assert items[0].guid == state.token_guid and silver == 65


def test_native_trade_rejects_ordinary_id_conflict_at_startup(tmp_path, cycle):
    """Reject the same payable ID in the ordinary and recurring profiles."""
    from pwm.config.models import Settings

    root = cycle.variants[0].root_mission_id
    contact = {"data_id": 500, "position": list(POINTS[0]), "radius": 0.25}
    ordinary = {
        "mission_id": root,
        "scene_class": 4,
        "npc": contact,
        "turn_in_npc": contact,
        "action": {"complete_on_accept": True},
        "silver": 3,
    }
    with (
        pytest.raises(ValueError, match="must not share"),
        serve(tmp_path / "collision.db", cycle, settings=Settings(), quest=[ordinary]),
    ):
        pytest.fail("The server opened conflicting ordinary and recurring missions")


@pytest.mark.parametrize("stage", [1, 2])
def test_native_trade_preserves_unfinished_ordinary_missions_during_profile_switch(tmp_path, cycle, stage):
    """Keep the saved ordinary progress and rewards while an unfinished entry blocks switching."""
    from pwm.config.models import Settings
    from pwm.db import missions
    from pwm.db.query import table_exists

    path = tmp_path / "existing-world.db"
    root = cycle.variants[0].root_mission_id
    contact = {"data_id": 500, "position": list(POINTS[0]), "radius": 0.25}
    ordinary = {
        "mission_id": root,
        "scene_class": 4,
        "npc": contact,
        "turn_in_npc": contact,
        "action": {"complete_on_accept": True},
        "silver": 3,
    }
    with serve(path, None, settings=Settings(), quest=[ordinary]) as game:
        role = game.create_role(ACCOUNT, "ExistingCourier", {2: 0, 3: 1}, [])["id"]
        with game.world.transaction(write=True) as db:
            assert missions.accept(db, role, root, stage, None)
            (legacy_token,) = add_items(db, role, game.bag, 501, 1, bound=True).values()
            save_wallet_balance(db, role, SILVER_COIN, 37)
    with (
        pytest.raises(ValueError, match=rf"unfinished ordinary mission {root}"),
        serve(path, cycle, settings=Settings()),
    ):
        pytest.fail("The recurring profile opened over a saved ordinary mission")
    with serve(path, None, settings=Settings(), quest=[ordinary]) as game:
        with game.world.transaction(write=True) as db:
            assert missions.mission_stage(db, role, root) == stage
            assert not table_exists(db, mission_periods.Attempt.__tablename__)
            assert load_bag(db, role) == {0: legacy_token}
            assert wallet_balance(db, role, SILVER_COIN, 0) == 37
            assert missions.advance(db, role, root, stage, missions.TURNED_IN)
    with serve(path, cycle, settings=Settings(), slots=2) as office:
        with office.game.world.transaction() as db:
            assert missions.mission_stage(db, role, root) == missions.TURNED_IN
        assert status(office, role) == ({0: legacy_token}, 37, None)
        assert office.begin(ACCOUNT, role, root, 600)
        walk(office, role, 0, 1)
        saved = status(office, role)
        assert not office.report(ACCOUNT, role, root, 601, legacy_token.guid)
        assert status(office, role) == saved
        assert office.report(ACCOUNT, role, root, 601, saved[2].token_guid)
        assert status(office, role)[0][0] == legacy_token


def test_ordinary_follow_up_requires_legacy_or_recurring_terminal_payment(tmp_path, cycle):
    """Keep the original report gated by an actual paid terminal step for each role."""
    from pwm.config.models import Settings
    from pwm.db import missions

    variant = cycle.variants[0]
    root = variant.root_mission_id
    terminal = variant.steps[-1].mission_id
    contact = {"data_id": 500, "position": list(POINTS[0]), "radius": 0.25}
    ordinary = {
        "mission_id": 20,
        "scene_class": 4,
        "npc": contact,
        "turn_in_npc": contact,
        "action": {"complete_on_accept": True},
        "prerequisite_id": None,
        "trade_prerequisite": {"family_id": cycle.statistics_id, "mission_id": terminal},
    }
    for wrong_cycle in (None, cycle):
        wrong_gate = {"family_id": cycle.statistics_id, "mission_id": root}
        with (
            pytest.raises(ValueError, match="requires an enabled trade terminal step"),
            serve(
                tmp_path / "invalid-follow-up.db",
                wrong_cycle,
                settings=Settings(),
                quest=[ordinary | {"trade_prerequisite": wrong_gate}],
            ),
        ):
            pytest.fail("The ordinary report opened without the matching recurring terminal")
    with serve(tmp_path / "follow-up.db", cycle, settings=Settings(), quest=[ordinary]) as office:
        game = office.game
        runner, legacy, other = [
            game.create_role(ACCOUNT, name, {2: 0, 3: 1}, [])["id"] for name in ("Runner", "Legacy", "Other")
        ]
        follow_up = game.missions[20]
        scene = game.scenes[4]
        assert game.change_mission(ACCOUNT, runner, follow_up, commit=False, contact_scene=scene) is None
        with game.world.transaction(write=True) as db:
            assert missions.accept(db, legacy, terminal, missions.TURNED_IN, None)
            assert mission_periods.begin(db, other, cycle.statistics_id + 1, EPOCH.date(), terminal, 500)
            current = mission_periods.latest(db, other, cycle.statistics_id + 1)
            assert mission_periods.advance(db, current, None, None)
        assert game.change_mission(ACCOUNT, legacy, follow_up, commit=False, contact_scene=scene) is True
        assert game.change_mission(ACCOUNT, other, follow_up, commit=False, contact_scene=scene) is None
        assert office.begin(ACCOUNT, runner, root, 600)
        for index, step in enumerate(variant.steps):
            target = (index + 1) % len(POINTS)
            walk(office, runner, index, target)
            assert office.report(ACCOUNT, runner, step.mission_id, 600 + target, status(office, runner)[2].token_guid)
        with game.world.transaction() as db:
            assert missions.mission_stage(db, runner, terminal) is None
        assert game.change_mission(ACCOUNT, runner, follow_up, commit=False, contact_scene=scene) is True
        assert game.change_mission(ACCOUNT, runner, follow_up, commit=False, contact_scene=scene) is None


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


def test_recurring_route_retains_the_exact_paid_prefix_on_resume(cycle):
    """Reuse the saved token chain on the next day and refuse a second same-day start."""
    variant = cycle.variants[0]
    terminal = variant.steps[-1].mission_id
    by_mission = recurring_paths(cycle)
    schedule = by_mission[terminal]
    started = cycle.policy.epoch_utc
    day = (started - datetime(1970, 1, 1, tzinfo=timezone.utc).date()).days
    remaining = [step.mission_id for step in variant.steps[4:]]
    snapshot = {
        "level": 1,
        "world_day": day + 1,
        "trade": {
            "start_day": started.isoformat(),
            "root_mission_id": variant.root_mission_id,
            "next_mission_id": remaining[0],
        },
    }
    assert schedule["max_active_chains"] == schedule["max_daily_starts"] == 1
    assert schedule["experience_before_goal"] == variant.total_experience - variant.steps[-1].experience
    assert schedule["operations"][-1]["grant"] is None
    assert recurring_offer(cycle, schedule, snapshot, None) == {
        "kind": "resume",
        "root_mission_id": variant.root_mission_id,
        "next_mission_id": remaining[0],
        "remaining_turn_ins": remaining,
    }
    snapshot["world_day"] = day
    snapshot["trade"]["next_mission_id"] = None
    assert recurring_offer(cycle, schedule, snapshot, None) == {"kind": "daily_limit"}


@pytest.mark.parametrize("calendar_name,variant_index", [("utc_midnight", 0), ("world_day", -1)])
def test_trade_calendar_resolves_midnight_independently_of_the_world_reset(cycle, calendar_name, variant_index):
    """Distinguish two rotations in the hours between UTC midnight and world reset."""
    cycle.policy.calendar = calendar_name
    timestamp = int(EPOCH.timestamp()) + 3600
    day = (timestamp - 4 * 3600) // 86400
    root = cycle.variants[variant_index].root_mission_id
    schedule = recurring_paths(cycle)[root]
    current = {"world_day": day, "world_time": timestamp, "level": 1}
    expected = {"kind": "start_candidate", "root_mission_id": root, "next_mission_id": root}
    assert recurring_offer(cycle, schedule, current, None, reset_offset=4 * 3600) == expected
    assert recurring_offer(cycle, schedule, {"world_time": timestamp}, None, reset_offset=4 * 3600) == expected
    without_clock = current.copy()
    without_clock.pop("world_time")
    assert recurring_offer(cycle, schedule, without_clock, None, reset_offset=4 * 3600) == (
        {"kind": "calendar_unverified", "level": 1} if calendar_name == "utc_midnight" else expected
    )


def test_older_open_utc_trade_is_certain_without_a_clock_on_the_current_day(cycle):
    """Continue an active receipt when both possible calendar dates accept it."""
    cycle.policy.calendar = "utc_midnight"
    timestamp = int(EPOCH.timestamp())
    world_day = timestamp // 86400
    receipt_day = EPOCH.date() - timedelta(days=1)
    variant = cycle.variants[-1]
    root = variant.root_mission_id
    schedule = recurring_paths(cycle)[root]
    snapshot = {
        "world_day": world_day,
        "trade": {
            "start_day": receipt_day.isoformat(),
            "root_mission_id": root,
            "next_mission_id": root,
        },
    }
    assert recurring_offer(cycle, schedule, snapshot, None, reset_offset=4 * 3600) == {
        "kind": "resume",
        "root_mission_id": root,
        "next_mission_id": root,
        "remaining_turn_ins": [root],
    }
