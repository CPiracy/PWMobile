"""Exercise database-backed group isolation across game service restarts."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from functools import partial
from threading import Barrier

import pytest
import test_global_game as fixture
import test_phoenix_deadline
from sqlalchemy import update

from pwm.api.local_world import LocalWorldServer
from pwm.db import combat as combat_store
from pwm.db import roles, visits
from pwm.db.errors import IntegrityError
from pwm.db.query import execute
from pwm.db.schema import ensure_tables
from pwm.game import local_party
from pwm.game.global_game import GlobalGameServer, Scene
from pwm.game.global_phoenix import DESTINATION, SOURCE


def test_parallel_visits_share_a_template_but_never_a_room(tmp_path):
    """Keep simultaneous teams, results, rewards and return points separate across restarts."""
    accounts = {f"user{i}": f"local-visit-isolation-account-key-{i}" for i in range(6)}
    entries = tuple(zip(accounts, range(1, 7), strict=True))
    source = Scene(
        SOURCE, (1, 2, 3), phoenix_readiness=True, phoenix_admission_roles=tuple(range(1, 7)), party_instance_size=3
    )
    room, combat = test_phoenix_deadline.PhoenixDeadlineTest.timed_room()
    room = replace(room, copy_reward={"role_ids": tuple(range(1, 7)), "item_id": 11002, "quantity": 1})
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
        for account, role in first:
            restored = game.restore_group_visit(account, game.role(account, role))
            assert (restored["scene_class"], restored["x"]) == (SOURCE, role)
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
