"""Exercise database-backed group isolation across game service restarts."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from copy import deepcopy
from dataclasses import replace
from functools import partial
from struct import pack, unpack
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import test_global_game as fixture
import test_phoenix_deadline
from loopback_client import pending_packets, position
from protocol.fixture_fields import integer, scalar_fields
from sqlalchemy import delete, select, update

from pwm.api.local_world import LocalWorldServer
from pwm.db import combat as combat_store
from pwm.db import roles, visits
from pwm.db.errors import IntegrityError
from pwm.db.query import execute
from pwm.db.schema import ensure_tables
from pwm.game import local_party
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_phoenix import DESTINATION, SOURCE
from pwm.game.navigation import PoleGrid
from pwm.runtime import _reserve_worker


@pytest.mark.parametrize("named", [True, False])
def test_parallel_visits_share_a_template_but_never_a_room(tmp_path, named):
    """Keep simultaneous teams, results, rewards and return points separate across restarts."""
    accounts = {f"user{i}": f"local-visit-isolation-account-key-{i}" for i in range(6)}
    entries = tuple(zip(accounts, range(1, 7), strict=True))
    roster = tuple(range(1, 7)) if named else ()
    source = Scene(SOURCE, (1, 2, 3), phoenix_readiness=True, phoenix_admission_roles=roster, party_instance_size=3)
    room, combat = test_phoenix_deadline.PhoenixDeadlineTest.timed_room()
    room = replace(room, copy_reward={"role_ids": roster or "participants", "item_id": 11002, "quantity": 1})
    launch = partial(
        GlobalGameServer,
        port=0,
        scene=source,
        bag={"slots": 2, "items": {"11002": {"max_stack": 10, "bound": True}}},
        extra_scenes=(room,),
        combat=combat,
        send_mask=fixture.SERVER_MASK,
        scene_players=True,
        starting_stats=fixture.LAB_STARTING_STATS,
    )
    server = partial(LocalWorldServer, tmp_path / "visits.db", port=0, accounts=accounts)
    first, second = entries[:3], entries[3:]

    with server() as web, launch(web) as game:
        web.clock = lambda: 1000
        for account, role in entries:
            assert game.create_role(account, f"Visitor{role}", {2: 0, 3: 1}, [])["id"] == role
        with web.transaction(write=True) as db:
            for team in (first, second):
                party = local_party.create(db, team[0][1])
                for account, role in team:
                    if role != team[0][1]:
                        local_party.join(db, role, party)
                    assert roles.update_role_position(db, account, role, (role, 2.5, 3), source, source.ground_profile)
        before = web.account_for_session(entries[0][0])
        assert game.claim_group_copy_reward(before, 1)[0] == 404
        for team in (first, second):
            assert game.persist_phoenix_admission(team, room, ready_deadline=1050)
        numbers = [game.group_copy_result(*entry)["instance"] for entry in entries]
        assert numbers == [37, 37, 37, 38, 38, 38]
        for account, role in first:
            restored = game.restore_group_visit(account, game.role(account, role))
            assert restored["scene_instance"] == 37
        with web.transaction(write=True) as db:
            combat_store.save_impact(db, (DESTINATION, 37, 9210), 0, 1, 1, 1100000, 1000100)
        assert game.group_copy_result(*first[0])["status"] == "cleared"
        assert game.group_copy_result(*second[0])["status"] == "active"
        winner = web.account_for_session(first[0][0])
        other = web.account_for_session(second[0][0])
        assert game.claim_group_copy_reward(winner, 1)[0] == 201
        assert game.claim_group_copy_reward(winner, 1)[1]["error"] == "group_copy_reward_claimed"
        assert game.claim_group_copy_reward(other, 4)[1]["error"] == "group_copy_reward_not_ready"

    with server() as web, launch(web) as game:
        web.clock = lambda: 1020
        for account, role in second:
            restored = game.restore_group_visit(account, game.role(account, role))
            assert restored["scene_instance"] == 38
        assert (
            game.claim_group_copy_reward(web.account_for_session(first[0][0]), 1)[1]["error"]
            == "group_copy_reward_claimed"
        )
        for account, role in first:
            restored = game.restore_group_visit(account, game.role(account, role))
            assert (restored["scene_class"], restored["x"]) == (SOURCE, role)
            assert game.claim_group_copy_reward(web.account_for_session(account), role)[0] == 404
        assert game.persist_phoenix_admission(first, room, ready_deadline=1050)
        assert [game.group_copy_result(*entry)["instance"] for entry in entries] == [39, 39, 39, 38, 38, 38]
        assert game.group_copy_result(*first[0])["status"] == "active"
        assert (
            game.claim_group_copy_reward(web.account_for_session(first[0][0]), 1)[1]["error"]
            == "group_copy_reward_not_ready"
        )

        with web.transaction(write=True) as db:
            for role, reused in ((1, 38), (2, 0)):
                for model, column in ((visits.Visit, "instance"), (roles.Role, "scene_instance")):
                    statement = update(model.__table__).where(model.character_id == role).values({column: reused})
                    execute(db, statement)
        for account, role in first[:2]:
            restored = game.restore_group_visit(account, game.role(account, role))
            assert (restored["scene_class"], restored["x"]) == (SOURCE, role)
        assert game.group_copy_result(*second[0])["status"] == "active"

    extended = replace(room, copy_deadline=1300)
    with server() as web, launch(web, extra_scenes=(extended,)) as game:
        web.clock = lambda: 1150
        for account, role in entries[2:]:
            restored = game.restore_group_visit(account, game.role(account, role))
            assert (restored["scene_class"], restored["x"]) == (SOURCE, role)


def test_allocations_serialize_and_never_wrap(tmp_path):
    """Allocate four concurrent numbers and refuse the first number outside positive int32."""
    with LocalWorldServer(tmp_path / "numbers.db", port=0, accounts=fixture.ACCOUNTS) as web:
        with web.transaction(write=True) as db:
            ensure_tables(db, visits.InstanceCounter, visits.RoomOwner, visits.Visit, combat_store.PrivateTarget)
            visits.initialize_counter(db, Scene(DESTINATION, (0, 0, 0), instance=0))
        barrier = Barrier(4)

        def reserve(_):
            """Start all writers together, each with its own connection."""
            barrier.wait(timeout=10)
            with web.transaction(write=True) as db:
                return visits.allocate(db)

        with ThreadPoolExecutor(max_workers=4) as pool:
            assert sorted(pool.map(reserve, range(4))) == [1, 2, 3, 4]
        with web.transaction(write=True) as db:
            ensure_tables(db, combat_store.SharedSpawn)
            retired = (91, 2147483646, 100)
            combat_store.save_impact(db, retired, 5, 10, 1, None, None)
            template = Scene(DESTINATION, (0, 0, 0), instance=0)
            visits.initialize_counter(db, template)
            assert visits.allocate(db) == 5
            execute(db, delete(visits.InstanceCounter))
            visits.initialize_counter(db, template)
            assert visits.allocate(db) == 2147483647
            visits.initialize_counter(db, template)
            with pytest.raises(IntegrityError):
                visits.allocate(db)


@pytest.mark.parametrize("unavailable", ["missing", "instance", "surface", "safe"])
def test_closed_visit_keeps_origin_until_return_is_possible(tmp_path, unavailable, capsys):
    """Retry a closed visit after a missing or invalid return map is restored.

    Args:
        tmp_path: Persistent database directory across service launches.
        unavailable: Failure affecting the recorded return route.
        capsys: Captured server diagnostics.
    """
    accounts = fixture.ACCOUNTS | {"third": "third-group-origin-retry-test-key"}
    entries = tuple(zip(accounts, range(1, 4), strict=True))
    header = pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1)
    cell = pack("<IBBHH", 0, 1, 0, 250, 200)
    ground = PoleGrid(header + cell * 3)
    source = Scene(
        SOURCE,
        (0.25, 2.5, 0.25),
        ground=ground,
        require_ground_contact=True,
        phoenix_readiness=True,
        phoenix_admission_roles=(1, 2, 3),
    )
    origin = (1.25, 2.5, 0.25)
    room, combat = test_phoenix_deadline.PhoenixDeadlineTest.timed_room()
    launch = partial(
        GlobalGameServer,
        port=0,
        scene=source,
        extra_scenes=(room,),
        combat=combat,
        send_mask=fixture.SERVER_MASK,
        scene_players=True,
        starting_stats=fixture.LAB_STARTING_STATS,
    )
    server = partial(LocalWorldServer, tmp_path / "origin.db", port=0, accounts=accounts)
    account, role = entries[0]

    with server() as web, launch(web) as game:
        web.clock = lambda: 1000
        for member_account, member in entries:
            assert game.create_role(member_account, f"Visitor{member}", {2: 0, 3: 1}, [])["id"] == member
        with web.transaction(write=True) as db:
            party = local_party.create(db, role)
            for _, member in entries[1:]:
                local_party.join(db, member, party)
            assert roles.update_role_position(db, account, role, origin, source, source.ground_profile) == 1
        assert game.persist_phoenix_admission(entries, room, ready_deadline=1050)
        with web.transaction(write=True) as db:
            combat_store.save_impact(db, (DESTINATION, 37, 9210), 0, 1, 1, 1100000, 1000100)
        assert game.group_copy_result(account, role)["status"] == "cleared"
        saved = game.role(account, role)
        with web.transaction() as db:
            visit = dict(visits.current(db, role))
            room_owner = dict(visits.owner(db, visit))
        assert (visit["origin"], visit["origin_instance"], tuple(visit[axis] for axis in "xyz")) == (SOURCE, 1, origin)

    safe = (0.75, 2.5, 0.25)
    if unavailable == "missing":
        changed = {"scene": Scene(11, (0, 0, 0)), "extra_scenes": (), "combat": None}
    elif unavailable == "instance":
        changed = {"scene": replace(source, instance=2, recovery_point=safe), "recovery_cast_ms": 6000}
    else:
        raised = pack("<IBBHH", 0, 1, 0, 425, 400)
        changed = {"scene": replace(source, ground=PoleGrid(header + cell * 2 + raised))}
        if unavailable == "safe":
            changed.update(scene=replace(changed["scene"], recovery_point=safe), recovery_cast_ms=6000)

    with server() as web, launch(web, **changed) as game:
        web.clock = lambda: 1020
        if unavailable == "safe":
            with patch.object(roles, "update_role_position", return_value=0), pytest.raises(IntegrityError):
                game.restore_group_visit(account, saved)
        else:
            assert game.restore_group_visit(account, saved) is None
            events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
            (blocked,) = [row for row in events if row["event"] == "game_visit_restore_rejected"]
            assert blocked["reason"] == f"origin_{unavailable}"
            assert (blocked["role_id"], blocked["origin"], blocked["origin_instance"]) == (role, SOURCE, 1)
        assert game.role(account, role) == saved
        with web.transaction() as db:
            assert dict(visits.current(db, role)) == visit
            assert dict(visits.owner(db, visit)) == room_owner

    retry = changed["scene"] if unavailable == "safe" else replace(source, recovery_point=safe)
    with server() as web, launch(web, scene=retry, recovery_cast_ms=6000) as game:
        web.clock = lambda: 1030
        assert game.group_copy_result(account, role)["status"] == "cleared"
        restored = game.restore_group_visit(account, game.role(account, role))
        assert (restored["scene_class"], restored["scene_instance"], tuple(restored[axis] for axis in "xyz")) == (
            SOURCE,
            1,
            safe if unavailable == "safe" else origin,
        )
        assert game.role(account, role) == restored
        with web.transaction() as db:
            assert visits.current(db, role) is None
        assert game.restore_group_visit(account, restored) == restored


def test_group_origin_recovers_saved_precision_edge_after_restart(tmp_path):
    """Return a previously supported position at the nearest checked wire coordinate."""
    accounts = fixture.ACCOUNTS | {"third": "third-group-precision-edged-position-test-key"}
    entries = tuple(zip(accounts, range(1, 4), strict=True))
    header = pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 1.0, 10.0, 2, 2)
    cell = pack("<IBBHH", 0, 1, 0, 250, 200)
    gap = pack("<IBB", 0, 0, 0)
    source = Scene(
        SOURCE,
        (0.25, 2.5, 0.25),
        ground=PoleGrid(header + cell * 2 + gap * 2),
        require_ground_contact=True,
        phoenix_readiness=True,
        party_instance_size=3,
    )
    original = (0.4999999999, 2.5, 0.25)
    expected = source.correct_saved_entry(original, source.ground_profile)
    assert source.accepts_saved_position(original, source.ground_profile)
    assert not source.accepts_entry_position(original, source.ground_profile)
    assert expected is not None
    assert source.ground.cell_at(*expected[::2]) == source.ground.cell_at(*original[::2])
    room, combat = test_phoenix_deadline.PhoenixDeadlineTest.timed_room()
    launch = partial(
        GlobalGameServer,
        port=0,
        scene=source,
        extra_scenes=(room,),
        combat=combat,
        send_mask=fixture.SERVER_MASK,
        scene_players=True,
        starting_stats=fixture.LAB_STARTING_STATS,
    )
    server = partial(LocalWorldServer, tmp_path / "precision-origin.db", port=0, accounts=accounts)
    account, role = entries[0]
    with server() as web, launch(web) as game:
        web.clock = lambda: 1000
        for member_account, member in entries:
            assert game.create_role(member_account, f"Visitor{member}", {2: 0, 3: 1}, [])["id"] == member
        with web.transaction(write=True) as db:
            party = local_party.create(db, role)
            for _, member in entries[1:]:
                local_party.join(db, member, party)
            assert roles.update_role_position(db, account, role, original, source, source.ground_profile) == 1
        assert game.persist_phoenix_admission(entries, room, ready_deadline=1050)
        with web.transaction() as db:
            visit = visits.current(db, role)
            assert tuple(visit[axis] for axis in "xyz") == original

    with server() as web, launch(web) as game:
        web.clock = lambda: room.copy_deadline
        saved = game.role(account, role)
        restored = game.restore_group_visit(account, saved)
        assert restored is not None
        assert (restored["scene_class"], restored["scene_instance"]) == (SOURCE, source.instance)
        assert tuple(restored[axis] for axis in "xyz") == expected
        with web.transaction() as db:
            assert visits.current(db, role) is None
            assert visits.current(db, entries[1][1]) is not None
        for member_account, member in entries[1:]:
            returned = game.restore_group_visit(member_account, game.role(member_account, member))
            assert tuple(returned[axis] for axis in "xyz") == source.spawn


@pytest.fixture(scope="module", params=[(1, 2, 3, 4), ()], ids=["named", "live"])
def admitted_party_seed(tmp_path_factory, request):
    """Start three of four eligible characters in a timed room on a persistent world."""
    accounts = {f"user{i}": f"synthetic-repeated-party-room-key-{i}" for i in range(4)}
    entries = tuple(zip(accounts, range(1, 5), strict=True))
    source = Scene(
        SOURCE, (1, 2, 3), phoenix_readiness=True, phoenix_admission_roles=request.param, party_instance_size=3
    )
    room, combat = test_phoenix_deadline.PhoenixDeadlineTest.timed_room()
    launch = partial(
        GlobalGameServer,
        port=0,
        scene=source,
        extra_scenes=(room,),
        combat=combat,
        send_mask=fixture.SERVER_MASK,
        scene_players=True,
        starting_stats=fixture.LAB_STARTING_STATS,
    )
    server = partial(
        LocalWorldServer, tmp_path_factory.mktemp("admitted-party") / "timeout.db", port=0, accounts=accounts
    )
    with server() as web, launch(web) as game:
        web.clock = lambda: 1000
        for account, role in entries:
            assert game.create_role(account, f"Visitor{role}", {2: 0, 3: 1}, [])["id"] == role
        with web.transaction(write=True) as db:
            party = local_party.create(db, 1)
            for _, member in entries[1:3]:
                local_party.join(db, member, party)
        assert game.persist_phoenix_admission(entries[:2], room, ready_deadline=1050) is None
        assert game.persist_phoenix_admission(entries, room, ready_deadline=1050) is None
        assert game.persist_phoenix_admission(entries[1:], room, ready_deadline=1050) is None
        assert game.persist_phoenix_admission(entries[:3], room, ready_deadline=1050)

    return server, launch, room, entries, party


@pytest.fixture
def admitted_party(tmp_path, admitted_party_seed):
    """Provide an isolated world containing the independently validated admission."""
    source, launch, room, entries, party = admitted_party_seed
    path = tmp_path / "timeout.db"
    with (
        closing(sqlite3.connect(source.args[0].as_uri() + "?mode=ro", uri=True)) as reader,
        closing(sqlite3.connect(path)) as copy,
    ):
        reader.backup(copy)
    server = partial(LocalWorldServer, path, **deepcopy(source.keywords))
    launch, room = deepcopy((launch, room))
    return server, launch, room, entries, party


def replacement_terrain(scene):
    """Raise the terrain so existing return positions require the same map's safe point.

    Args:
        scene: Map where the group started.

    Returns:
        Replacement with a valid safe point distinct from the spawn.
    """
    cell = pack("<IBBHH", 0, 1, 0, 250, 200)
    ground = PoleGrid(pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1) + cell * 3)
    safe = (0.75, 2.5, 0.25)
    return replace(
        scene,
        spawn=(0.25, 2.5, 0.25),
        ground=ground,
        require_ground_contact=True,
        recovery_point=safe,
    )


def test_invalid_origin_uses_same_instance_safe_only_when_leaving(admitted_party):
    """Preserve active visits and use the checked return for departure and expiry.

    Args:
        admitted_party: A persisted admission before the source terrain changes.
    """
    server, launch, room, entries, _ = admitted_party
    source = replacement_terrain(launch.keywords["scene"])
    safe = source.recovery_point
    with server() as web, launch(web, scene=source, recovery_cast_ms=6000) as game:
        web.clock = lambda: 1020
        account, role = entries[0]
        saved = game.role(account, role)
        assert game.restore_group_visit(account, saved) == saved
        with pytest.raises(IntegrityError):
            game.persist_scene_entry(account, saved, source, position=source.spawn)
        assert game.role(account, role) == saved
        with web.transaction() as db:
            visit = visits.current(db, role)
            assert visits.return_point(visit, replace(source, recovery_point=(7.0, 2.5, 0.25))) is None
        game.persist_scene_entry(account, saved, source, position=safe)
        web.clock = lambda: room.copy_deadline + 1
        for account, role in entries[1:3]:
            assert game.restore_group_visit(account, game.role(account, role)) is not None
        for account, role in entries[:3]:
            returned = game.role(account, role)
            assert (returned["scene_class"], returned["scene_instance"]) == (SOURCE, source.instance)
            assert tuple(returned[axis] for axis in "xyz") == safe
            with web.transaction() as db:
                assert visits.current(db, role) is None


@pytest.mark.parametrize(
    "batches", [((1,), (0,), (2,)), ((0,), (2,), (1,)), ((0, 1, 2),)], ids=["failed-first", "failed-last", "concurrent"]
)
@pytest.mark.parametrize("failure", ["position", "visit-delete"])
def test_expired_visits_keep_failed_return_for_retry(admitted_party, batches, failure):
    """Preserve a failed participant's original visit while other participants return.

    Args:
        admitted_party: Persisted admission before the source terrain changes.
        batches: Participants attempting recovery in sequential or concurrent batches.
        failure: Refuse either the position write or the expected visit deletion.
    """
    server, launch, room, entries, _ = admitted_party
    source = replacement_terrain(launch.keywords["scene"])
    safe = source.recovery_point
    failed_account, failed_role = entries[1]
    with server() as web, launch(web, scene=source, recovery_cast_ms=6000) as game:
        web.clock = lambda: room.copy_deadline
        saved = {role: game.role(account, role) for account, role in entries}
        with web.transaction() as db:
            failed_visit = dict(visits.current(db, failed_role))
            owner = dict(visits.owner(db, failed_visit))
        with web.transaction(write=True) as db:
            assert visits.current(db, entries[3][1]) is None
            visits.finish(db, entries[3][1])
        if failure == "visit-delete":
            with closing(web.connect()) as database, database:
                database.execute(f"""
                    CREATE TRIGGER skip_group_visit_delete BEFORE DELETE ON global_group_visits
                    WHEN OLD.character_id = {failed_role}
                    BEGIN SELECT RAISE(IGNORE); END
                """)

        update_position = roles.update_role_position

        def fail_one(database, account, role, *args, **kwargs):
            """Reject a single participant's position write."""
            if failure == "position" and role == failed_role:
                return 0
            return update_position(database, account, role, *args, **kwargs)

        def recover(entry, barrier):
            """Start all participants' recovery together."""
            account, role = entry
            barrier.wait(timeout=10)
            if role == failed_role:
                with pytest.raises(IntegrityError):
                    game.restore_group_visit(account, saved[role])
                return None
            return game.restore_group_visit(account, saved[role])

        returned = {}
        with (
            patch.object(roles, "update_role_position", side_effect=fail_one),
            ThreadPoolExecutor(max_workers=3) as pool,
        ):
            for batch in batches:
                barrier = Barrier(len(batch))
                futures = {index: pool.submit(recover, entries[index], barrier) for index in batch}
                returned.update({index: future.result(timeout=15) for index, future in futures.items()})

        for index, (account, role) in enumerate(entries[:3]):
            result = returned[index]
            if role == failed_role:
                assert result is None
                assert game.role(account, role) == saved[role]
            else:
                assert (result["scene_class"], result["scene_instance"], tuple(result[axis] for axis in "xyz")) == (
                    SOURCE,
                    source.instance,
                    safe,
                )
                assert game.role(account, role) == result
        assert game.role(*entries[3]) == saved[entries[3][1]]
        with web.transaction() as db:
            assert set(db.scalars(select(visits.Visit.character_id))) == {failed_role}
            assert dict(visits.current(db, failed_role)) == failed_visit
            assert dict(visits.owner(db, failed_visit)) == owner
            assert db.scalars(select(visits.InstanceCounter.last_id)).one() == room.instance

    with server() as web, launch(web, scene=source, recovery_cast_ms=6000) as game:
        web.clock = lambda: room.copy_deadline + 1
        if failure == "visit-delete":
            with closing(web.connect()) as database, database:
                database.execute("DROP TRIGGER skip_group_visit_delete")
        restored = game.restore_group_visit(failed_account, game.role(failed_account, failed_role))
        assert (
            restored["scene_class"],
            restored["scene_instance"],
            tuple(restored[axis] for axis in "xyz"),
        ) == (SOURCE, source.instance, safe)
        assert game.role(failed_account, failed_role) == restored
        with web.transaction() as db:
            assert not list(db.scalars(select(visits.Visit.character_id)))
            assert not list(db.scalars(select(visits.RoomOwner.instance)))
            assert db.scalars(select(visits.InstanceCounter.last_id)).one() == room.instance


def synchronize(client):
    """Collect application packets before the server acknowledges a heartbeat.

    Args:
        client: Connected game client.

    Returns:
        Application packets keyed by message number.
    """
    client.send(1)
    packets = []
    for packet in pending_packets(client, "recovery heartbeat"):
        if packet == (2, b""):
            return dict(packets)
        packets.append(packet)


def assert_assignment(checks, client, scene, point):
    """Check the persisted map, room and coordinates.

    Args:
        checks: Game test helper.
        client: Connected game client.
        scene: Expected map and room.
        point: Expected coordinates.
    """
    fixture.assert_game_config(checks, client)
    assignment = checks.take(client, 10954)
    checks.take(client, 12507)
    assert (assignment[1], assignment[2]) == (scene.class_id, scene.instance)
    assert tuple(unpack("<f", assignment[field])[0] for field in (6, 7, 8)) == point


@pytest.fixture(params=[False, True], ids=["root", "floor"])
def recovery_secondary(request):
    """Select the admission map or its secondary floor.

    Args:
        request: Parametrized pytest request.

    Returns:
        Whether the session starts on the secondary floor.
    """
    return request.param


@pytest.fixture
def recovery_world(admitted_party, recovery_secondary, request):
    """Open a personal timed admission under a controlled clock.

    Args:
        admitted_party: Database with saved group membership and admission.
        recovery_secondary: Whether to enter the secondary floor.
        request: Optional scene or reward variation.

    Yields:
        Running test world with the current and adjacent scene profiles.
    """
    server, launch, room, entries, _ = admitted_party
    floor = Scene(91, (12, 8, 3), instance=room.instance, exit_to=SOURCE, recovery_point=(13, 8, 3))
    source = replace(launch.keywords["scene"], party_floors=[floor.class_id])
    room = replace(room, recovery_point=(3, 0, 0))
    mode = getattr(request, "param", "safe")
    if mode in ("origin-safe", "blocked-origin"):
        source = replacement_terrain(source)
    if mode == "blocked-origin":
        source = replace(source, recovery_point=None)
    if mode in ("no-safe", "origin-safe", "blocked-origin"):
        room, floor = replace(room, recovery_point=None), replace(floor, recovery_point=None)
    if mode == "invalid-safe":
        room, floor = (replace(replacement_terrain(scene), recovery_point=(99, 2.5, 99)) for scene in (room, floor))
    if mode == "trapped":
        cell = pack("<IBBHH", 0, 1, 0, 250, 200)
        gap = pack("<IBB", 0, 0, 0)
        terrain = PoleGrid(pack("<4sI4fii", b"POLE", 2, 0.5, 2.5, 0.5, 10.0, 5, 1) + cell + gap + cell * 3)
        room, floor = (
            replace(
                scene,
                spawn=(0.25, 2.5, 0.25),
                ground=terrain,
                require_ground_contact=True,
                recovery_point=(1.25, 2.5, 0.25),
            )
            for scene in (room, floor)
        )
    if mode in ("victory", "victory-auto"):
        room = replace(
            room,
            copy_reward={
                "role_ids": "participants",
                "item_id": 11002,
                "quantity": 1,
                "grant_on_clear": mode == "victory-auto",
            },
        )
    account_id, role = entries[1]
    key = server.keywords["accounts"][account_id]
    current, adjacent = (floor, room) if recovery_secondary else (room, floor)
    with (
        server() as web,
        launch(
            web,
            scene=source,
            extra_scenes=(room, floor),
            recovery_cast_ms=6000,
            bag={"slots": 2, "items": {"11002": {"max_stack": 10, "bound": True}}},
        ) as game,
        fixture.running_listeners(web, game),
        patch("pwm.game.global_game.Timer") as timers,
    ):
        now = [1000]
        web.clock = lambda: now[0]
        web.game = game
        if recovery_secondary:
            with web.transaction(write=True) as db:
                assert roles.update_role_position(db, account_id, role, floor.spawn, floor, floor.ground_profile)
        other_role = (
            game.create_role(account_id, "NewCharacter", {2: 0, 3: 1}, [])["id"] if mode == "changed-role" else None
        )
        yield SimpleNamespace(
            web=web,
            game=game,
            timers=timers,
            now=now,
            entries=entries,
            role=role,
            account_id=account_id,
            key=key,
            checks=fixture.GlobalGameTest(),
            source=source,
            current=current,
            room=room,
            adjacent=adjacent,
            other_role=other_role,
            mode=mode,
        )


@contextmanager
def recovery_client(world):
    """Select the recovering role, acknowledge its scene and snapshot the visits.

    Args:
        world: Running recovery fixture.

    Yields:
        Connected player with the original role, visit and room records.
    """
    with world.checks.connect(world.game, world.checks.ticket(world.web, world.key)[1]) as client:
        world.checks.take(client, 10003)
        client.send(11271, integer(1, world.role))
        world.checks.take(client, 12354)
        assert_assignment(world.checks, client, world.current, world.current.spawn)
        client.send(10276, integer(1, 1))
        synchronize(client)
        saved = world.game.role(world.account_id, world.role)
        others = {entry: world.game.role(*entry) for entry in world.entries if entry != (world.account_id, world.role)}
        with world.web.transaction() as db:
            original = {member: dict(visits.current(db, member)) for member in (1, 2, 3)}
            owner = dict(visits.owner(db, original[world.role]))
        yield SimpleNamespace(client=client, saved=saved, original=original, owner=owner, others=others)
        assert {entry: world.game.role(*entry) for entry in others} == others
        with world.web.transaction() as db:
            assert {member: dict(visits.current(db, member)) for member in (1, 3)} == {
                member: original[member] for member in (1, 3)
            }
            assert dict(visits.owner(db, original[world.role])) == owner


def prepare_recovery(world, session):
    """Start, cancel and repeat Stuck without committing an early transfer.

    Args:
        world: Running recovery fixture.
        session: Connected recovering role.

    Returns:
        Completion callback for the second six-second cast.
    """
    client = session.client
    client.send(12537, integer(1, 2))
    messages = synchronize(client)
    world.timers.assert_called_once()
    animation = dict(scalar_fields(messages[10639]))
    assert (animation[1], animation[2], animation[10]) == (900901, world.role, 1)
    delay, fire, args = world.timers.call_args.args
    assert delay == 6
    assert world.game.role(world.account_id, world.role) == session.saved
    client.send(10177)
    assert world.checks.take(client, 10937) == {1: world.role, 2: 1, 3: 9009}
    world.timers.return_value.cancel.assert_called_once()
    client.send(12537, integer(1, 2))
    world.checks.take(client, 10639)
    fire(*args)
    assert world.game.role(world.account_id, world.role) == session.saved
    world.timers.assert_called()
    delay, complete, args = world.timers.call_args.args
    assert delay == 6 and world.timers.call_count == 2
    world.now[0] += 6
    return partial(complete, *args)


def complete_recovery(session, finish):
    """Expire a controlled timer and ensure a duplicate callback has no effect.

    Args:
        session: Connected recovering role.
        finish: Callback created by the original preparation.

    Returns:
        Application packets received after the completion.
    """
    finish()
    messages = synchronize(session.client)
    finish()
    duplicate = synchronize(session.client)
    assert not ({10937, 10049, 10954} & duplicate.keys())
    return messages | duplicate


def assert_recovery_state(world, scene, point, visit):
    """Check durable position and personal visit after completing a cast.

    Args:
        world: Running recovery fixture.
        scene: Expected map and room.
        point: Expected coordinates.
        visit: Expected personal visit, or None after departure.

    Returns:
        Saved role snapshot for comparing the subsequent login.
    """
    saved = world.game.role(world.account_id, world.role)
    assert (saved["scene_class"], saved["scene_instance"], tuple(saved[k] for k in "xyz")) == (
        scene.class_id,
        scene.instance,
        point,
    )
    with world.web.transaction() as db:
        current = visits.current(db, world.role)
        assert (dict(current) if current is not None else None) == visit
    return saved


def assert_recovery_reentry(world, scene, point, saved=None):
    """Reconnect the original role and check the assigned destination.

    Args:
        world: Running recovery fixture.
        scene: Expected map and room.
        point: Expected coordinates.
        saved: Optional role snapshot to compare after login.
    """
    with world.checks.connect(world.game, world.checks.ticket(world.web, world.key)[1]) as client:
        world.checks.take(client, 10003)
        client.send(11271, integer(1, world.role))
        world.checks.take(client, 12354)
        assert_assignment(world.checks, client, scene, point)
        if saved is not None:
            assert world.game.role(world.account_id, world.role) == saved


@pytest.mark.parametrize("peer_rejoined", [False, True])
def test_active_group_recovery_stays_on_floor(recovery_world, peer_rejoined):
    """Recover to the verified Safe in the same unique room and floor.

    Args:
        recovery_world: Running group recovery fixture.
        peer_rejoined: Whether a different participant renews their membership.
    """
    world = recovery_world
    with recovery_client(world) as session:
        finish = prepare_recovery(world, session)
        if peer_rejoined:
            with world.web.transaction(write=True) as db:
                _, peer = world.entries[2]
                membership = local_party.party_for(db, peer)
                local_party.leave(db, peer, membership["id"], membership["membership_id"])
                local_party.join(db, peer, membership["id"])
                assert local_party.party_for(db, peer)["membership_id"] != membership["membership_id"]
        messages = complete_recovery(session, finish)
        assert dict(scalar_fields(messages[10937])) == {1: world.role, 2: 2, 3: 900901}
        assert 10049 in messages
        point = world.current.recovery_point
        saved = assert_recovery_state(world, world.current, point, session.original[world.role])
    assert_recovery_reentry(world, world.current, point, saved)


@pytest.mark.parametrize("recovery_world", ["trapped"], indirect=True)
def test_stuck_recovers_an_isolated_piece_of_floor(recovery_world):
    """Recover from an isolated surface where ordinary movement cannot exit.

    Args:
        recovery_world: Admission with a gap between the spawn and Safe.
    """
    world = recovery_world
    with recovery_client(world) as session:
        blocked_step = (0.75, 2.5, 0.25)
        assert not world.current.accepts_move(world.current.spawn, blocked_step)
        session.client.send(13032, position(blocked_step))
        assert 10049 in synchronize(session.client)
        assert world.game.role(world.account_id, world.role) == session.saved
        finish = prepare_recovery(world, session)
        messages = complete_recovery(session, finish)
        assert dict(scalar_fields(messages[10937])) == {1: world.role, 2: 2, 3: 900901}
        point = world.current.recovery_point
        assert_recovery_state(world, world.current, point, session.original[world.role])
        step = (1.75, 2.5, 0.25)
        assert world.current.accepts_move(point, step)
        session.client.send(13032, position(step))
        synchronize(session.client)
        saved = assert_recovery_state(world, world.current, step, session.original[world.role])
    assert_recovery_reentry(world, world.current, step, saved)


@pytest.mark.parametrize("recovery_world", ["no-safe", "invalid-safe", "origin-safe"], indirect=True)
def test_unusable_floor_safe_returns_to_personal_origin(recovery_world):
    """Leave a room with no checked Safe using the personal origin or its Safe.

    Args:
        recovery_world: Scene and origin terrain variation.
    """
    world = recovery_world
    with recovery_client(world) as session:
        finish = prepare_recovery(world, session)
        messages = complete_recovery(session, finish)
        assert dict(scalar_fields(messages[10937])) == {1: world.role, 2: 2, 3: 900901}
        assert 10954 in messages
        point = visits.return_point(session.original[world.role], world.source)
        origin = tuple(session.original[world.role][axis] for axis in "xyz")
        if world.mode == "origin-safe":
            assert point == world.source.recovery_point and point != origin
        else:
            assert point == origin
        saved = assert_recovery_state(world, world.source, point, None)
    assert_recovery_reentry(world, world.source, point, saved)


@pytest.mark.parametrize("invalidated", ["membership", "rejoined", "deadline"])
def test_group_recovery_returns_if_admission_expires(recovery_world, invalidated):
    """Return to the personal origin after losing admission during a cast.

    Args:
        recovery_world: Running group recovery fixture.
        invalidated: Membership removal, renewed membership or the room deadline.
    """
    world = recovery_world
    with recovery_client(world) as session:
        finish = prepare_recovery(world, session)
        if invalidated != "deadline":
            with world.web.transaction(write=True) as db:
                membership = local_party.party_for(db, world.role)
                local_party.leave(db, world.role, membership["id"], membership["membership_id"])
                if invalidated == "rejoined":
                    local_party.join(db, world.role, membership["id"])
                    renewed = local_party.party_for(db, world.role)
                    assert renewed["membership_id"] != membership["membership_id"]
        else:
            world.now[0] = world.room.copy_deadline
        messages = complete_recovery(session, finish)
        assert dict(scalar_fields(messages[10937])) == {1: world.role, 2: 2, 3: 900901}
        assert 10954 in messages
        point = visits.return_point(session.original[world.role], world.source)
        saved = assert_recovery_state(world, world.source, point, None)
    assert_recovery_reentry(world, world.source, point, saved)


def test_group_recovery_cannot_override_copy_leave(recovery_world):
    """Cancel a pending recovery when the character leaves the copy.

    Args:
        recovery_world: Active group and character on the selected floor.
    """
    world = recovery_world
    with recovery_client(world) as session:
        finish = prepare_recovery(world, session)
        point = visits.return_point(session.original[world.role], world.source)
        session.client.send(10449)
        assignment = world.checks.take(session.client, 10954)
        assert (assignment[1], assignment[2]) == (world.source.class_id, world.source.instance)
        assert tuple(unpack("<f", assignment[field])[0] for field in (6, 7, 8)) == point
        synchronize(session.client)
        assert not ({10937, 10049, 10954} & complete_recovery(session, finish).keys())
        saved = assert_recovery_state(world, world.source, point, None)
    assert_recovery_reentry(world, world.source, point, saved)


def test_group_recovery_cannot_override_reconnected_role(recovery_world):
    """Discard an old cast when its character reconnects to the same room.

    Args:
        recovery_world: Active group and character on the selected floor.
    """
    world = recovery_world
    with recovery_client(world) as session:
        finish = prepare_recovery(world, session)
    with recovery_client(world) as reconnected:
        assert reconnected.saved == session.saved
        assert not ({10937, 10049, 10954} & complete_recovery(reconnected, finish).keys())
        saved = assert_recovery_state(world, world.current, world.current.spawn, session.original[world.role])
    assert_recovery_reentry(world, world.current, world.current.spawn, saved)


@pytest.mark.parametrize("recovery_world", ["blocked-origin", "no-safe"], indirect=True)
def test_group_recovery_retains_visit_when_return_fails(recovery_world):
    """Keep the original visit if its surface or the position write fails.

    Args:
        recovery_world: Blocked origin or an origin whose write will fail.
    """
    world = recovery_world
    with recovery_client(world) as session:
        finish = prepare_recovery(world, session)
        if world.mode == "no-safe":
            with patch.object(roles, "update_role_position", return_value=0):
                messages = complete_recovery(session, finish)
        else:
            messages = complete_recovery(session, finish)
        assert dict(scalar_fields(messages[10937])) == {1: world.role, 2: 1, 3: 9009}
        assert 10954 not in messages and 10049 not in messages
        saved = assert_recovery_state(world, world.current, world.current.spawn, session.original[world.role])
    assert_recovery_reentry(world, world.current, world.current.spawn, saved)


def test_expired_recovery_reconnects_if_assignment_fails(recovery_world):
    """Preserve the committed personal return after the client assignment fails.

    Args:
        recovery_world: Admitted role on a timed group floor.
    """
    world = recovery_world
    with recovery_client(world) as session:
        finish = prepare_recovery(world, session)
        world.now[0] = world.room.copy_deadline
        account = world.web.account_for_session(world.account_id)
        with patch.object(world.game, "persist_scene_entry", side_effect=IntegrityError("assignment failed")):
            finish()
        point = visits.return_point(session.original[world.role], world.source)
        saved = assert_recovery_state(world, world.source, point, None)
        assert world.game.active_handler(account, world.role) is None
        while (packet := session.client.receive_before_disconnect()) is not None:
            opcode, payload = packet
            assert opcode != 10954
            if opcode == 10937:
                assert dict(scalar_fields(payload)) == {1: world.role, 2: 2, 3: 900901}
    assert_recovery_reentry(world, world.source, point, saved)


def test_active_recovery_reconnects_if_correction_fails(recovery_world):
    """Resume the committed Safe after its publication fails on the current floor.

    Args:
        recovery_world: Admitted role in an active group floor.
    """
    world = recovery_world
    with recovery_client(world) as session:
        finish = prepare_recovery(world, session)
        account = world.web.account_for_session(world.account_id)
        handler = world.game.active_handler(account, world.role)
        with patch.object(handler, "send_position_correction", side_effect=OSError("correction failed")):
            finish()
        point = world.current.recovery_point
        saved = assert_recovery_state(world, world.current, point, session.original[world.role])
        assert world.game.active_handler(account, world.role) is None
        while (packet := session.client.receive_before_disconnect()) is not None:
            opcode, payload = packet
            assert opcode not in (10049, 10954)
            if opcode == 10937:
                assert dict(scalar_fields(payload)) == {1: world.role, 2: 2, 3: 900901}
    assert_recovery_reentry(world, world.current, point, saved)


def test_group_recovery_rejects_replaced_visit(recovery_world):
    """An earlier timer cannot change a newly saved personal admission.

    Args:
        recovery_world: Running group recovery fixture.
    """
    world = recovery_world
    with recovery_client(world) as session:
        finish = prepare_recovery(world, session)
        with world.web.transaction(write=True) as db:
            execute(db, update(visits.Visit).where(visits.Visit.character_id == world.role).values(x=6))
        messages = complete_recovery(session, finish)
        assert dict(scalar_fields(messages[10937])) == {1: world.role, 2: 1, 3: 9009}
        assert 10954 not in messages and 10049 not in messages
        updated_visit = session.original[world.role] | {"x": 6}
        saved = assert_recovery_state(world, world.current, world.current.spawn, updated_visit)
    assert_recovery_reentry(world, world.current, world.current.spawn, saved)


def test_group_recovery_cannot_override_a_floor_change(recovery_world):
    """An earlier timer cannot overwrite a completed floor transfer.

    Args:
        recovery_world: Running group recovery fixture.
    """
    world = recovery_world
    with recovery_client(world) as session:
        finish = prepare_recovery(world, session)
        account = world.web.account_for_session(world.account_id)
        with account.lock:
            handler = world.game.active_handler(account, world.role)
            handler.enter_scene(session.saved, destination=world.adjacent, entry_position=world.adjacent.spawn)
        synchronize(session.client)
        assert world.timers.return_value.cancel.call_count == 2
        assert not ({10937, 10049, 10954} & complete_recovery(session, finish).keys())
        saved = assert_recovery_state(world, world.adjacent, world.adjacent.spawn, session.original[world.role])
    assert_recovery_reentry(world, world.adjacent, world.adjacent.spawn, saved)


@pytest.mark.parametrize("recovery_world", ["changed-role"], indirect=True)
def test_group_recovery_cannot_override_another_role(recovery_world):
    """A pending timer cannot affect a newly selected role.

    Args:
        recovery_world: Running group fixture with a second owned character.
    """
    world = recovery_world
    with recovery_client(world) as session:
        finish = prepare_recovery(world, session)
        session.client.send(11386, integer(1, 2))
        synchronize(session.client)
        session.client.send(11271, integer(1, world.other_role))
        synchronize(session.client)
        session.client.send(10276, integer(1, 1))
        synchronize(session.client)
        other = world.game.role(world.account_id, world.other_role)
        assert world.timers.return_value.cancel.call_count == 2
        assert not ({10937, 10049, 10954} & complete_recovery(session, finish).keys())
        assert world.game.role(world.account_id, world.other_role) == other
        saved = assert_recovery_state(world, world.current, world.current.spawn, session.original[world.role])
    assert_recovery_reentry(world, world.current, world.current.spawn, saved)


@pytest.mark.parametrize("recovery_world", ["victory", "victory-auto"], indirect=True)
def test_group_recovery_preserves_victory_rewards(recovery_world):
    """Leave the normal victory and reward path available during recovery.

    A scene refresh can finish after both recovery heartbeats. On the main
    floor it retires the defeated target and updates progress before the result.

    Args:
        recovery_world: Manual or automatic group reward fixture.
    """
    world = recovery_world
    with recovery_client(world) as session:
        finish = prepare_recovery(world, session)
        with world.web.transaction(write=True) as db:
            combat_store.save_impact(
                db, (DESTINATION, world.room.instance, 9210), 0, 1, 1, 1100000, world.now[0] * 1000
            )
        assert world.game.group_copy_result(world.account_id, world.role)["status"] == "cleared"
        messages = complete_recovery(session, finish)
        assert dict(scalar_fields(messages[10937])) == {1: world.role, 2: 1, 3: 9009}
        assert 10954 not in messages and 10049 not in messages
        assert_recovery_state(world, world.current, world.current.spawn, session.original[world.role])
        account = world.web.account_for_session(world.account_id)
        if world.mode == "victory-auto":
            if 11977 not in messages:
                for opcode, payload in pending_packets(session.client, 11977):
                    assert opcode in (10528, 11038, 11977) and opcode not in messages
                    messages[opcode] = payload
                    if opcode == 11977:
                        break
            if world.current is world.room:
                assert dict(scalar_fields(messages[10528])) == {1: 9210}
                assert dict(scalar_fields(messages[11038])) == {
                    1: 1,
                    2: 1,
                    3: DESTINATION,
                    4: world.room.copy_deadline,
                    5: 0,
                }
            remaining_ms = (world.room.copy_deadline - world.now[0]) * 1000
            assert dict(scalar_fields(messages[11977])) == {1: 1, 2: DESTINATION, 11: remaining_ms}
        else:
            assert world.game.claim_group_copy_reward(account, world.role)[0] == 201
        assert world.game.claim_group_copy_reward(account, world.role)[0] == 409
        point = visits.return_point(session.original[world.role], world.source)
    assert_recovery_reentry(world, world.source, point)


@pytest.mark.parametrize("invalidated", ["membership", "deadline", "foreign-owner"])
@pytest.mark.parametrize("secondary", [False, True], ids=["root", "floor"])
def test_recovery_keeps_group_visit_origin_and_other_members(admitted_party, invalidated, secondary):
    """Reject Stuck in a stale private room and keep its personal return.

    Args:
        admitted_party: Persisted active group and its original world positions.
        invalidated: Loss of membership, expiration or mismatched room ownership.
        secondary: Whether the participant is on the second map of the same visit.
    """
    server, launch, room, entries, party = admitted_party
    floor = Scene(91, (12, 8, 3), instance=room.instance, exit_to=SOURCE, recovery_point=(13, 8, 3))
    source = replace(launch.keywords["scene"], recovery_point=(4, 5, 6), party_floors=[floor.class_id])
    room = replace(room, recovery_point=(3, 0, 0))
    current_scene = floor if secondary else room
    account_id, role = entries[1]
    key = server.keywords["accounts"][account_id]
    checks = fixture.GlobalGameTest()

    with (
        server() as web,
        launch(web, scene=source, extra_scenes=(room, floor), recovery_cast_ms=6000) as game,
        fixture.running_listeners(web, game),
        patch("pwm.game.global_game.Timer") as timers,
    ):
        web.clock = lambda: 1000
        web.game = game
        if secondary:
            with web.transaction(write=True) as db:
                assert roles.update_role_position(db, account_id, role, floor.spawn, floor, floor.ground_profile)
        with checks.connect(game, checks.ticket(web, key)[1]) as client:
            checks.take(client, 10003)
            client.send(11271, integer(1, role))
            checks.take(client, 12354)
            assert_assignment(checks, client, current_scene, current_scene.spawn)
            client.send(10276, integer(1, 1))
            synchronize(client)
            account = web.account_for_session(account_id)
            saved = game.role(account_id, role)
            others = {entry: game.role(*entry) for entry in entries if entry != (account_id, role)}
            with web.transaction() as db:
                origin = dict(visits.current(db, role))
                remaining = {member: dict(visits.current(db, member)) for member in (1, 3)}
            with account.lock:
                handler = game.active_handler(account, role)
                assert handler is not None
                assert (handler.scene.class_id, handler.scene.instance) == (current_scene.class_id, room.instance)
                with web.transaction() as db:
                    assert game.permits_room_action(db, saved, handler.scene)
                if invalidated == "membership":
                    with web.transaction(write=True) as db:
                        membership = local_party.party_for(db, role)
                        local_party.leave(db, role, party, membership["membership_id"])
                        local_party.join(db, 4, party)
                elif invalidated == "foreign-owner":
                    with web.transaction(write=True) as db:
                        execute(
                            db,
                            update(visits.RoomOwner)
                            .where(visits.RoomOwner.instance == room.instance)
                            .values(party_id=99),
                        )
                else:
                    web.clock = lambda: room.copy_deadline
                    handler.sync_scene_players()
                    assert checks.take(client, 11977) == {1: 0, 2: room.class_id, 11: 0}
                with web.transaction() as db:
                    assert not game.permits_room_action(db, saved, handler.scene)
                handler.begin_recovery()
                assert handler.pending_cast is None
                assert game.role(account_id, role) == saved
                restored = game.restore_group_visit(account_id, saved)
                assert restored is not None
                point = tuple(origin[axis] for axis in "xyz")
                assert (restored["scene_class"], restored["scene_instance"], tuple(restored[k] for k in "xyz")) == (
                    origin["origin"],
                    origin["origin_instance"],
                    point,
                )
                handler.begin_recovery()
                assert handler.pending_cast is None
                assert game.role(account_id, role) == restored
                handler.enter_scene(restored)
            assert_assignment(checks, client, source, point)
            client.send(10276, integer(1, 1))
            synchronize(client)
            timers.assert_not_called()
            assert game.role(account_id, role) == restored
            assert {entry: game.role(*entry) for entry in others} == others
            with web.transaction() as db:
                assert visits.current(db, role) is None
                assert {member: dict(visits.current(db, member)) for member in remaining} == remaining


def test_expiry_between_selection_and_restore_uses_personal_origin(admitted_party):
    """Check the deadline inside the restoring transaction even if selection was earlier.

    Args:
        admitted_party: Saved roles with an active visit on a persistent server.
    """
    server, launch, room, entries, _ = admitted_party
    with server() as web, launch(web) as game:
        web.clock = lambda: room.copy_deadline - 1
        account, role = entries[0]
        selected = game.role(account, role)
        assert game.restore_group_visit(account, selected) == selected
        with web.transaction() as db:
            origin = visits.current(db, role)
        transaction = web.transaction

        def expire_on_write(*, write=False):
            """Move the test clock to the deadline on the first write."""
            if write:
                web.clock = lambda: room.copy_deadline
            return transaction(write=write)

        with patch.object(web, "transaction", side_effect=expire_on_write):
            returned = game.restore_group_visit(account, selected)
        assert returned["scene_class"] == origin["origin"]
        assert returned["scene_instance"] == origin["origin_instance"]
        assert tuple(returned[axis] for axis in "xyz") == tuple(origin[axis] for axis in "xyz")
        assert game.restore_group_visit(account, selected) is None
        with web.transaction() as db:
            assert visits.current(db, role) is None


def test_shortened_deadline_stays_closed_after_profile_restored(admitted_party):
    """Keep the room closed for an offline participant after a timeout was observed."""
    server, launch, room, entries, _ = admitted_party
    with server() as web, launch(web, extra_scenes=(replace(room, copy_deadline=1030),)) as game:
        web.clock = lambda: 1031
        assert game.group_copy_result(*entries[0])["status"] == "timeout"
        account, role = entries[0]
        returned = game.restore_group_visit(account, game.role(account, role))
        assert returned["scene_class"] == SOURCE

    with server() as web, launch(web) as game:
        web.clock = lambda: 1040
        account, role = entries[1]
        returned = game.restore_group_visit(account, game.role(account, role))
        assert returned["scene_class"] == SOURCE


@pytest.mark.parametrize("stale_save", [False, True], ids=["live-transfer", "saved-map"])
def test_phoenix_visit_cannot_enter_another_dungeon(admitted_party, stale_save):
    """Keep another dungeon's map out of the Phoenix visit on transfer and login.

    Args:
        admitted_party: Database with three admitted Phoenix participants.
        stale_save: Whether to restore a role already saved on the unrelated map.
    """
    server, launch, room, entries, _ = admitted_party
    source = replacement_terrain(launch.keywords["scene"])
    foreign = Scene(
        5,
        source.spawn,
        instance=room.instance,
        exit_to=SOURCE,
        ground=source.ground,
        require_ground_contact=True,
        copy_progress=True,
        npcs=(SceneNpc(3010, 3011, source.spawn, 1, 2),),
        group_dungeon={
            "activity_id": 2021,
            "minimum_level": 1,
            "minimum_members": 3,
            "seconds": 900,
            "position": list(source.spawn),
            "radius": 2,
        },
    )
    combat = launch.keywords["combat"]
    combat = combat | {
        "targets": [
            *combat["targets"],
            {"scene_class": foreign.class_id, "server_id": 3010, "hp": 1, "shared_respawn_ms": 60_000},
        ]
    }
    account, role = entries[0]
    with server() as web, launch(web, scene=source, extra_scenes=(room, foreign), combat=combat) as game:
        web.clock = lambda: 1020
        web.game = game
        if stale_save:
            with web.transaction(write=True) as db:
                assert roles.update_role_position(db, account, role, foreign.spawn, foreign, foreign.ground_profile)
        returned = source if stale_save else room
        checks = fixture.GlobalGameTest()
        key = server.keywords["accounts"][account]
        with fixture.running_listeners(web, game), checks.connect(game, checks.ticket(web, key)[1]) as client:
            checks.take(client, 10003)
            client.send(11271, integer(1, role))
            assert checks.take(client, 12354) == {1: 0, 2: role}
            assert_assignment(checks, client, returned, source.recovery_point if stale_save else room.spawn)
            client.send(10276, integer(1, 1))
            synchronize(client)
            if not stale_save:
                assert not game.transfer_role(account, role, foreign.class_id)
                assert 10954 not in synchronize(client)
        saved = game.role(account, role)
        assert (saved["scene_class"], saved["scene_instance"]) == (returned.class_id, returned.instance)
        with web.transaction() as db:
            assert (visits.current(db, role) is None) is stale_save
            assert visits.current(db, entries[1][1])["instance"] == room.instance


@pytest.mark.parametrize("secondary", [False, True], ids=["room", "floor"])
def test_delayed_entry_cannot_overwrite_an_offline_return(admitted_party, secondary):
    """Preserve the committed personal return against a delayed scene position write.

    Args:
        admitted_party: Persistent database with three admitted group members.
        secondary: Whether the delayed write targets a secondary floor.
    """
    server, launch, room, entries, _ = admitted_party
    floor = Scene(91, (12, 8, 3), instance=room.instance, exit_to=SOURCE)
    source = replace(launch.keywords["scene"], party_floors=[floor.class_id])
    account, role = entries[0]
    with server() as web, launch(web, scene=source, extra_scenes=(room, floor)) as game:
        web.clock = lambda: 1000
        selected = game.role(account, role)
        root = game.visit_room(selected["scene_instance"], room.copy_deadline)
        scene = game.visit_map(root, floor.class_id) if secondary else root
        with web.transaction() as db:
            origin = dict(visits.current(db, role))
        web.clock = lambda: room.copy_deadline
        returned = game.restore_group_visit(account, selected)
        assert tuple(returned[axis] for axis in "xyz") == tuple(origin[axis] for axis in "xyz")
        assert returned["scene_class"] == SOURCE
        with pytest.raises(IntegrityError):
            game.persist_scene_entry(account, selected, scene, position=scene.spawn)
        assert game.role(account, role) == returned
        with web.transaction() as db:
            assert visits.current(db, role) is None


def test_delayed_exit_does_not_finish_a_new_admission(admitted_party):
    """Reject an older visit's delayed return after the same group enters again.

    Args:
        admitted_party: Persistent database with three admitted group members.
    """
    server, launch, room, entries, _ = admitted_party
    source = launch.keywords["scene"]
    account, role = entries[0]
    with server() as web, launch(web) as game:
        web.clock = lambda: 1000
        old = game.role(account, role)
        assert old["scene_instance"] == room.instance
        origins = {}
        for member_account, member in entries[:3]:
            selected = game.role(member_account, member)
            with web.transaction() as db:
                visit = visits.current(db, member)
                origins[member] = tuple(visit[axis] for axis in "xyz")
            game.persist_scene_entry(member_account, selected, source, position=origins[member])
        assert game.persist_phoenix_admission(entries[:3], room, ready_deadline=1050)
        new = game.role(account, role)
        assert new["scene_instance"] == room.instance + 1
        with web.transaction() as db:
            current_visit = dict(visits.current(db, role))
            owner = dict(visits.owner(db, current_visit))
        with pytest.raises(IntegrityError, match="Group visit changed"):
            game.persist_scene_entry(account, old, source, position=origins[role])
        assert game.role(account, role) == new
        with web.transaction() as db:
            assert dict(visits.current(db, role)) == current_visit
            assert dict(visits.owner(db, current_visit)) == owner
        for member_account, member in entries[:3]:
            restored = game.restore_group_visit(member_account, game.role(member_account, member))
            assert restored["scene_instance"] == new["scene_instance"]


@pytest.mark.parametrize(
    "removed_floor,missing_counter",
    [(False, True), (True, True), (True, False)],
    ids=["configured-floor", "reconstruct-without-floor", "preserve-counter-without-floor"],
)
def test_missing_counter_reserves_saved_secondary_floor_state(admitted_party, removed_floor, missing_counter):
    """Keep retired floor progress private when reconstructing a missing counter.

    Args:
        admitted_party: Persistent world with three admitted members and another role.
        removed_floor: Whether the floor and combat profile are temporarily absent.
        missing_counter: Whether the saved counter must be reconstructed.
    """
    server, launch, room, entries, party = admitted_party
    target = 9901
    floor = Scene(
        91,
        (12, 8, 3),
        instance=room.instance,
        exit_to=SOURCE,
        npcs=(SceneNpc(target, target + 1, (12, 8, 3), 1, 2),),
    )
    source = replace(launch.keywords["scene"], party_floors=[floor.class_id])
    combat = launch.keywords["combat"]
    combat = combat | {
        "targets": [
            *combat["targets"],
            {"scene_class": floor.class_id, "server_id": target, "hp": 10, "shared_respawn_ms": 60000},
        ],
    }
    launch = partial(launch, scene=source, extra_scenes=(room, floor), combat=combat)
    account, role = entries[0]
    retired = (floor.class_id, room.instance, target)

    with server() as web, launch(web) as game:
        web.clock = lambda: 1000
        selected = game.role(account, role)
        root = game.visit_room(selected["scene_instance"], room.copy_deadline)
        visited_floor = game.visit_map(root, floor.class_id)
        game.persist_scene_entry(account, selected, visited_floor, position=floor.spawn)
        with web.transaction(write=True) as db:
            combat_store.save_impact(db, retired, 5, 10, 1, None, None)
        for member_account, member in entries[:3]:
            selected = game.role(member_account, member)
            with web.transaction() as db:
                visit = visits.current(db, member)
                point = tuple(visit[axis] for axis in "xyz")
            game.persist_scene_entry(member_account, selected, source, position=point)
        with web.transaction(write=True) as db:
            assert execute(db, select(visits.RoomOwner.instance)).fetchall() == []
            assert tuple(combat_store.current_spawn(db, retired)) == (5, 1, 10)
            if missing_counter:
                execute(db, delete(visits.InstanceCounter))
            departed = local_party.party_for(db, entries[1][1])
            local_party.leave(db, entries[1][1], party, departed["membership_id"])
            local_party.join(db, entries[3][1], party)

    if removed_floor:
        reduced_room = replace(room, copy_deadline=None, copy_progress=False)
        with (
            server() as web,
            launch(web, scene=replace(source, party_floors=[]), extra_scenes=(reduced_room,), combat=None) as game,
        ):
            web.clock = lambda: 1020
            members = (entries[0], entries[2], entries[3])
            admitted = game.persist_phoenix_admission(members, reduced_room, ready_deadline=1050)
            assert admitted is not None
            new_number = admitted[0]["scene_instance"]
            for member_account, member in members:
                saved = game.role(member_account, member)
                assert game.restore_group_visit(member_account, saved) == saved
                assert saved["scene_instance"] == new_number
    with server() as web, launch(web) as game:
        web.clock = lambda: 1020
        if not removed_floor:
            members = (entries[0], entries[2], entries[3])
            admitted = game.persist_phoenix_admission(members, room, ready_deadline=1050)
            assert admitted is not None
            new_number = admitted[0]["scene_instance"]
        root = game.visit_room(new_number, room.copy_deadline)
        new_floor = game.visit_map(root, floor.class_id)
        ((_, _, visible),) = game.shared_target_snapshot(new_floor)
        assert visible.hp == 10
        with web.transaction() as db:
            assert combat_store.current_spawn(db, (floor.class_id, new_number, retired[2])) is None
            assert tuple(combat_store.current_spawn(db, retired)) == (5, 1, 10)
        assert new_number == room.instance + 1
        assert game.role(*entries[1])["scene_class"] == SOURCE


def test_old_offline_membership_cannot_enter_new_room_of_same_party(admitted_party):
    """Keep the old visit separate when a party replaces a member and opens another room."""
    server, launch, room, entries, party = admitted_party
    first = entries[:3]
    second = (entries[0], entries[2], entries[3])
    with server() as web, launch(web) as game:
        web.clock = lambda: 1000
        with web.transaction(write=True) as db:
            combat_store.save_impact(db, (DESTINATION, 37, 9210), 0, 1, 1, 1100000, 1000100)
            former = local_party.party_for(db, 2)
            local_party.leave(db, 2, party, former["membership_id"])
            local_party.join(db, 4, party)
        for account, role in (first[0], first[2]):
            assert game.restore_group_visit(account, game.role(account, role))["scene_class"] == SOURCE
        assert game.persist_phoenix_admission(second, room, ready_deadline=1050)
        assert game.group_copy_result(*second[0])["instance"] == 38
        with web.transaction(write=True) as db:
            replaced = local_party.party_for(db, 4)
            local_party.leave(db, 4, party, replaced["membership_id"])
            local_party.join(db, 2, party)

    with server() as web, launch(web) as game:
        web.clock = lambda: 1020
        account, role = first[1]
        old = game.role(account, role)
        assert old["scene_instance"] == 37
        assert game.group_copy_result(account, role) is None
        assert game.restore_group_visit(account, old)["scene_class"] == SOURCE
        for account, role in (second[0], second[1]):
            assert game.restore_group_visit(account, game.role(account, role))["scene_instance"] == 38
        account, role = second[2]
        assert game.restore_group_visit(account, game.role(account, role))["scene_class"] == SOURCE


@pytest.mark.parametrize(
    "batches",
    (((1, 2, 3), (4, 5, 6, 7)), ((4, 5, 6, 7), (1, 2, 3)), ((1, 2, 3, 4, 5, 6, 7),)),
)
def test_restart_expired_and_active_groups_with_replaced_member(tmp_path, batches):
    """Reconnect an expired group and a changed active group in independent orders."""
    accounts = {f"user{i}": f"synthetic-order-group-visit-key-{i}" for i in range(1, 8)}
    entries = tuple(zip(accounts, range(1, 8), strict=True))
    source = Scene(
        SOURCE, (1, 2, 3), phoenix_readiness=True, phoenix_admission_roles=tuple(range(1, 7)), party_instance_size=3
    )
    room, combat = test_phoenix_deadline.PhoenixDeadlineTest.timed_room()
    extended = replace(room, copy_deadline=1300)
    launch = partial(
        GlobalGameServer,
        port=0,
        scene=source,
        extra_scenes=(room,),
        combat=combat,
        send_mask=fixture.SERVER_MASK,
        scene_players=True,
        starting_stats=fixture.LAB_STARTING_STATS,
    )
    server = partial(LocalWorldServer, tmp_path / "ordered-visits.db", port=0, accounts=accounts)
    first, second = entries[:3], entries[3:6]
    points = {role: (role, 2.5, 3) for _, role in entries}
    inside = {role: (role, 0.5, 1) for _, role in second}

    with server(start_game=launch) as web, web.game as game:
        web.clock = lambda: 1000
        for account, role in entries:
            assert game.create_role(account, f"Visitor{role}", {2: 0, 3: 1}, [])["id"] == role
        with web.transaction(write=True) as db:
            for group in (first, second):
                party = local_party.create(db, group[0][1])
                for _, role in group[1:]:
                    local_party.join(db, role, party)
            for account, role in entries:
                assert roles.update_role_position(db, account, role, points[role], source, source.ground_profile) == 1
        assert game.persist_phoenix_admission(first, room, ready_deadline=1050)

    launch_extended = partial(launch, extra_scenes=(extended,))
    with server(start_game=launch_extended) as web, web.game as game:
        web.clock = lambda: 1020
        assert game.persist_phoenix_admission(second, extended, ready_deadline=1050)
        active_room = replace(extended, instance=38)
        with web.transaction(write=True) as db:
            for account, role in second:
                assert (
                    roles.update_role_position(db, account, role, inside[role], active_room, active_room.ground_profile)
                    == 1
                )
            member = local_party.party_for(db, 5)
            local_party.leave(db, 5, member["id"], member["membership_id"])
            local_party.join(db, 7, member["id"])

    with ExitStack() as stack:
        web = stack.enter_context(server(start_game=launch_extended))
        game = stack.enter_context(web.game)
        web.clock = lambda: 1150
        _reserve_worker(stack)(web)
        _reserve_worker(stack)(game)
        case = fixture.GlobalGameTest()
        tickets = {role: case.ticket(web, accounts[account])[1] for account, role in entries}

        def reconnect(role, barrier):
            """Read the persisted assignment through native role selection."""
            with case.connect(game, tickets[role]) as client:
                case.take(client, 10003)
                barrier.wait(timeout=10)
                client.send(11271, integer(1, role))
                assert case.take(client, 12354) == {1: 0, 2: role}
                case.take(client, 12035)
                scene = case.take(client, 10954)
                point = tuple(unpack("<f", scene[field])[0] for field in (6, 7, 8))
                expected = (
                    (DESTINATION, 38, inside[role]) if role in (4, 6) else (SOURCE, source.instance, points[role])
                )
                assert (scene[1], scene[2], point) == expected
                case.take(client, 12507)

        for batch in batches:
            barrier = Barrier(len(batch))
            with ThreadPoolExecutor(max_workers=len(batch)) as pool:
                for future in [pool.submit(reconnect, role, barrier) for role in batch]:
                    future.result(timeout=15)

        with web.transaction() as db:
            assert set(db.scalars(select(visits.Visit.character_id))) == {4, 6}
            assert set(db.scalars(select(visits.RoomOwner.instance))) == {38}
            assert db.scalars(select(visits.InstanceCounter.last_id)).one() == 38
        for account, role in entries:
            saved = game.role(account, role)
            assert game.restore_group_visit(account, saved) == saved
            assert game.role(account, role) == saved
            if role in (4, 6):
                result = game.group_copy_result(account, role)
                assert (result["status"], result["instance"]) == ("active", 38)
            else:
                assert game.group_copy_result(account, role) is None


@pytest.mark.parametrize("size", [0, 2, 7, True, 3.0])
def test_live_party_size_requires_readiness_and_a_supported_size(size):
    """Keep admission opt-in and within the supported team size."""
    with pytest.raises(ValueError, match="Party instance size"):
        Scene(SOURCE, (0, 0, 0), phoenix_readiness=True, party_instance_size=size)


def test_party_size_alone_does_not_enable_admission():
    """Require an explicit readiness profile even when no characters are named."""
    with pytest.raises(ValueError, match="Party instance size"):
        Scene(SOURCE, (0, 0, 0), party_instance_size=3)


def test_participant_rewards_require_an_instance_with_persistent_membership(tmp_path):
    """Reject live recipients when only a readiness window is enabled."""
    source = Scene(SOURCE, (1, 2, 3), phoenix_readiness=True)
    room, combat = test_phoenix_deadline.PhoenixDeadlineTest.timed_room()
    reward = {"role_ids": "participants", "item_id": 11002, "quantity": 1}
    with LocalWorldServer(tmp_path / "rooms.db", port=0, accounts=fixture.ACCOUNTS) as web:
        with pytest.raises(ValueError, match="participant reward"):
            GlobalGameServer(
                web,
                0,
                source,
                extra_scenes=(replace(room, copy_reward=reward),),
                bag={"slots": 2, "items": {"11002": {"max_stack": 10, "bound": True}}},
                combat=combat,
                send_mask=fixture.SERVER_MASK,
                scene_players=True,
            )
