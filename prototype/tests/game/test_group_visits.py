"""Exercise database-backed group isolation across game service restarts."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from functools import partial
from struct import pack, unpack
from threading import Barrier
from unittest.mock import patch

import pytest
import test_global_game as fixture
import test_phoenix_deadline
from protocol.fixture_fields import integer
from sqlalchemy import select, update

from pwm.api.local_world import LocalWorldServer
from pwm.db import combat as combat_store
from pwm.db import roles, visits
from pwm.db.errors import IntegrityError
from pwm.db.query import execute
from pwm.db.schema import ensure_tables
from pwm.game import local_party
from pwm.game.global_game import GlobalGameServer, Scene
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
            execute(db, update(visits.InstanceCounter.__table__).values(last_id=2147483646))
            assert visits.allocate(db) == 2147483647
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


@pytest.fixture(params=[(1, 2, 3, 4), ()], ids=["named", "live"])
def admitted_party(tmp_path, request):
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
    server = partial(LocalWorldServer, tmp_path / "timeout.db", port=0, accounts=accounts)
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
def test_expired_visits_keep_failed_return_for_retry(admitted_party, batches):
    """Preserve a failed participant's original visit while other participants return.

    Args:
        admitted_party: Persisted admission before the source terrain changes.
        batches: Participants attempting recovery in sequential or concurrent batches.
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

        update_position = roles.update_role_position

        def fail_one(database, account, role, *args, **kwargs):
            """Reject a single participant's position write."""
            if role == failed_role:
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


@pytest.mark.parametrize("invalidated", ["membership", "deadline"])
@pytest.mark.parametrize("secondary", [False, True], ids=["root", "floor"])
def test_recovery_keeps_group_visit_origin_and_other_members(admitted_party, invalidated, secondary):
    """Reject Stuck in a stale private room and keep its personal return.

    Args:
        admitted_party: Persisted active group and its original world positions.
        invalidated: Membership removal or the expiration of the visit.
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

    def assigned(client, scene, point):
        """Check only the previously saved scene and its coordinates."""
        assignment = checks.take(client, 10954)
        checks.take(client, 12507)
        assert (assignment[1], assignment[2]) == (scene.class_id, scene.instance)
        assert tuple(unpack("<f", assignment[field])[0] for field in (6, 7, 8)) == point

    def acknowledged(client):
        """Synchronize with the session after acknowledging the scene."""
        client.send(10276, integer(1, 1))
        client.send(1)
        while packet := client.receive():
            if packet[0] == 2:
                return
            if packet[0] == 1:
                client.send(2)
        pytest.fail("Connection closed before the scene acknowledgement")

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
            fixture.assert_game_config(checks, client)
            assigned(client, current_scene, current_scene.spawn)
            acknowledged(client)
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
            fixture.assert_game_config(checks, client)
            assigned(client, source, point)
            acknowledged(client)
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
