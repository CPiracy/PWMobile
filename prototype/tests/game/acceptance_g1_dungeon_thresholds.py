"""Earn separate group results in two named dungeon families."""

from contextlib import ExitStack, contextmanager
from unittest.mock import patch

from acceptance_guild_commissions import GuildCareer
from acceptance_late_progression import CASE, Clock, fields
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from test_read_message_quest import packets_through_heartbeat

from pwm.db import missions, roles
from pwm.game import local_party
from pwm.game.global_game import COPY_SCENE_RESULT, ENTER_SCENE, LEAVE_COPY_SCENE
from pwm.game.global_phoenix import ANSWER, OPEN, RETRY_BUFFER_SECONDS, VIEW, WINDOW_SECONDS
from pwm.game.global_world_time import DAY_SECONDS
from pwm.protocol.global_wire import LOGIN_RESULT

CITY, CULTIVATION, CHALLENGE, EASY_COMBAT = 6, 5, 270, 2699
ACCOUNTS = {f"dungeon-{number}": f"synthetic-dungeon-acceptance-account-{number}-key" for number in range(3)}


@contextmanager
def selected(game, clock, account, role):
    """Use a separate authenticated connection for one confirmed participant."""
    with CASE.connect(game, CASE.ticket(game.world, ACCOUNTS[account])[1]) as client:
        CASE.take(client, LOGIN_RESULT)
        career = GuildCareer(game, client, clock, role, account)
        career.acknowledge(career.request(11271, (1, role)), CITY)
        yield career


def counts(career):
    """Read both counters from the authentic quest journal source."""
    quest = career.game.missions[EASY_COMBAT]
    with career.game.world.transaction() as db:
        return career.game.grouped_defeat_counts(db, career.role_id, quest)


def admit(party, room):
    """Use the native unanimous ready check in the correct city."""
    leader, second, third = party
    route = leader.game.scenes[room].group_dungeon
    leader.walk(route.entrance)
    assert fields(leader.request(OPEN, (1, room), (2, 1)), VIEW)
    waiting = second.request(ANSWER, (1, room), (2, 1))
    assert fields(waiting, VIEW) and not fields(waiting, ENTER_SCENE)
    final = third.request(ANSWER, (1, room), (2, 1))
    for member in party:
        member.acknowledge(final if member is third else packets_through_heartbeat(member.client), room)
    assert len({career.scene().instance for career in party}) == 1
    return leader.scene().instance


def leave(*members):
    """Return each acknowledged participant to their individual public origin."""
    for member in members:
        member.acknowledge(member.request(LEAVE_COPY_SCENE), CITY)


def clear(career):
    """Defeat every actual shared actor and prove the resulting room victory."""
    room = career.scene()
    models = {actor.data_id for actor in room.npcs if (room.class_id, actor.server_id) in career.game.combat_targets}
    expected = {4110, 4112} if room.class_id == CULTIVATION else {16302, 16303, 16346}
    assert models == expected
    for actor in room.npcs:
        if actor.data_id in expected:
            last = career.victory(*career.shared_target(actor.server_id))
    game = career.game
    result = game.group_copy_result(career.account, career.role_id)
    assert result is not None and result["status"] == "cleared"
    game.service_actions()
    assert fields(last + packets_through_heartbeat(career.client), COPY_SCENE_RESULT)[-1][1] == 1


def test_native_daily_thresholds_use_distinct_winning_parties_and_families(tmp_path):
    """Deny unqualified or departed roles, preserve separate counts and renew tomorrow."""
    clock = Clock(985_000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "daily-dungeons.sqlite3", ACCOUNTS, clock=clock) as (web, game),
    ):
        source = game.scenes[CITY]
        entries = {
            account: game.create_role(account, f"DungeonTest{index}", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])[
                "id"
            ]
            for index, account in enumerate(ACCOUNTS)
        }
        leader_id, second_id, third_id = entries.values()
        with web.transaction(write=True) as db:
            for account, role in entries.items():
                roles.save_stats(db, role, level=261)
                assert roles.update_role_position(db, account, role, source.spawn, source, source.ground_profile)
            group = local_party.create(db, leader_id)
            local_party.join(db, second_id, group)
        with ExitStack() as stack:
            party = tuple(
                stack.enter_context(selected(game, clock, account, role)) for account, role in entries.items()
            )
            leader, second, third = party
            quest = game.missions[EASY_COMBAT]
            for member in party:
                member.walk(quest.npc.area)
                member.accept(EASY_COMBAT)
            assert not fields(leader.request(OPEN, (1, CULTIVATION), (2, 1)), VIEW)
            with web.transaction(write=True) as db:
                local_party.join(db, third_id, group)
            first = admit(party, CHALLENGE)
            leave(second)
            clear(leader)
            assert counts(leader) == (1, 0)
            assert counts(second) == (0, 0)
            assert counts(third) == (1, 0)
            leave(leader, third)

            second_room = admit(party, CULTIVATION)
            clear(leader)
            assert counts(leader) == (1, 1)
            assert counts(second) == (0, 1)
            assert leader.stage(EASY_COMBAT) == missions.ACCEPTED
            leader.commit(EASY_COMBAT, False)
            leave(*party)

            clock.value += WINDOW_SECONDS + RETRY_BUFFER_SECONDS
            third_room = admit(party, CULTIVATION)
            leave(third)
            clear(leader)
            assert len({first, second_room, third_room}) == 3
            assert counts(leader) == (1, 2)
            assert counts(second) == (0, 2)
            assert counts(third) == (1, 1)
            assert leader.stage(EASY_COMBAT) == missions.TURNED_IN
            assert second.stage(EASY_COMBAT) == third.stage(EASY_COMBAT) == missions.ACCEPTED
            leave(leader, second)
            leader.walk(quest.npc.area)
            leader.accept(EASY_COMBAT, False)
        clock.value += DAY_SECONDS
        account = next(iter(entries))
        with selected(game, clock, account, leader_id) as leader:
            leader.walk(quest.npc.area)
            leader.accept(EASY_COMBAT)
            assert counts(leader) == (0, 0)
