"""Play the three compiled local match tutorials through native TCP."""

from contextlib import ExitStack, contextmanager
from unittest.mock import patch

from acceptance_guild_commissions import GuildCareer
from acceptance_late_progression import CASE, Clock, fields
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from protocol.fixture_fields import blob, integer
from test_growth_circle import ACCOUNTS
from test_read_message_quest import packets_through_heartbeat

from pwm.db import activity_matches, guild, missions, roles
from pwm.game import global_activity_matches as native
from pwm.game import global_activity_play as play
from pwm.game.global_combat import SHOW_DAMAGE, USE_SKILL
from pwm.game.global_game import GUILD_ALLIANCE_APPLY, GUILD_ALLIANCE_RESPONSE, LEAVE_COPY_SCENE
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE, MissionArea
from pwm.protocol.global_wire import LOGIN_RESULT

HEAVENFALL, VOID, WOLF = 8161, 8149, 4645


@contextmanager
def selected(game, clock, account, role):
    """Select and acknowledge an authenticated role at its committed position."""
    with CASE.connect(game, CASE.ticket(game.world, ACCOUNTS[account])[1]) as client:
        CASE.take(client, LOGIN_RESULT)
        career = GuildCareer(game, client, clock, role, account)
        career.acknowledge(career.request(11271, (1, role)), career.role()["scene_class"])
        yield career


def create_players(game, quest):
    """Stage old saves at the event tutor without granting the lesson."""
    players = {
        account: game.create_role(account, f"ActivityTester{index}", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        for index, account in enumerate(ACCOUNTS, 1)
    }
    scene = game.scenes[quest.npc.scene_class]
    with game.world.transaction(write=True) as db:
        for account, role in players.items():
            saved = roles.owned_role(db, account, role)
            roles.save_role_progression(db, dict(saved, level=79))
            assert roles.update_role_position(db, account, role, quest.npc.area.position, scene, scene.ground_profile)
    return players


def build_alliances(game, careers):
    """Activate two disjoint alliances using legitimate current guild leaders."""
    with game.world.transaction(write=True) as db:
        for index, career in enumerate(careers, 1):
            guild.enroll_leader(db, f"Trial Guild {index}", career.role_id, career.account, int(career.clock.value))
        groups = [guild.membership(db, career.role_id)["id"] for career in careers]
    for (first, second), (sender, recipient) in zip((careers[:2], careers[2:]), (groups[:2], groups[2:]), strict=True):
        first.client.send(GUILD_ALLIANCE_APPLY, blob(1, integer(1, recipient) + integer(2, 1)) + integer(2, 0))
        packets_through_heartbeat(first.client)
        with game.world.transaction() as db:
            assert native.allies(db, first.role_id) is None
        second.request(GUILD_ALLIANCE_RESPONSE, (1, sender), (2, 0))
        with game.world.transaction() as db:
            assert native.allies(db, first.role_id) == (sender, min(sender, recipient))
            assert native.allies(db, second.role_id) == (recipient, min(sender, recipient))


def enter_flags(careers, quest):
    """Enter only with a real same-mode match ticket and the assigned group."""
    rule = quest.activity_match
    first, second = careers
    if quest.mission_id == HEAVENFALL:
        first.request(native.SIGNUP, (1, 1))
        assert not fields(first.request(native.ENTER, (1, 1), (2, rule.scene_class), (3, 1), (4, 1), (5, 1)), 10954)
        second_ticket = second.request(native.SIGNUP, (1, 1))
        first_ticket = packets_through_heartbeat(first.client)
        for career, replies in zip(careers, (first_ticket, second_ticket), strict=True):
            (ticket,) = fields(replies, native.MATCH_INFO)
            wrong = ((1, ticket[5]), (2, ticket[1]), (3, ticket[2]), (4, ticket[3]), (5, 3 - ticket[4]))
            assert not fields(career.request(native.ENTER, *wrong), 10954)
            right = (*wrong[:-1], (5, ticket[4]))
            career.acknowledge(career.request(native.ENTER, *right), rule.scene_class)
    else:
        for career in careers:
            career.acknowledge(career.request(native.VOID_LOBBY), rule.lobby_scene)
        first.request(native.VOID_SIGNUP)
        assert not fields(first.request(native.VOID_ENTER), 10954)
        assert fields(second.request(native.VOID_SIGNUP), native.VOID_TICKET)
        for career in careers:
            career.acknowledge(career.request(native.VOID_ENTER), rule.scene_class)
    instance = first.scene().instance
    assert instance == second.scene().instance
    first.clock.value += 3
    return instance


def report(career, quest):
    """Compare earned currency with the native reward and deny a duplicate."""
    assert career.stage(quest.mission_id) == missions.COMPLETED
    career.acknowledge(career.request(LEAVE_COPY_SCENE), quest.npc.scene_class)
    career.walk(quest.turn_in_npc.area)
    before = career.holdings()
    career.commit(quest.mission_id)
    career.commit(quest.mission_id, False)
    assert tuple(a - b for a, b in zip(career.holdings(), before, strict=True)) == (
        quest.experience,
        quest.silver,
        quest.skill_soul,
    )


def take_flag(career, quest, *, try_early=False):
    """Complete an in-range timed capture and optionally probe an early finish."""
    rule = quest.activity_match
    flag = career.game.activity_matches.flags[quest.mission_id]
    career.walk(MissionArea(flag.position, 0.8), require_step=True)
    career.request(play.FLAG, (1, 1), (2, play.FLAG_BEGIN))
    if try_early:
        career.request(play.FLAG, (1, 1), (2, play.FLAG_FINISH))
        with career.game.world.transaction() as db:
            assert not activity_matches.match(db, career.scene().instance)["flag_side"]
    career.clock.value += rule.capture_seconds + 1
    career.request(play.FLAG, (1, 1), (2, play.FLAG_FINISH))
    with career.game.world.transaction() as db:
        instance = career.scene().instance
        running = activity_matches.match(db, instance)
        member = activity_matches.members(db, instance)[career.role_id]
        assert running["flag_owner"] == career.role_id
    career.walk(MissionArea(tuple(rule.spawn_points[member["side"] - 1]), 0.8), require_step=True)


def flag_round(game, careers, mission_id):
    """Use contested progress and count both winning and losing participants."""
    quest = game.missions[mission_id]
    for career in careers:
        career.accept(mission_id)
        career.commit(mission_id, False)
        assert not fields(career.request(MISSION_SPECIAL_OPERATE, (1, mission_id)), 10954)
    instance = enter_flags(careers, quest)
    first, second = careers
    take_flag(first, quest, try_early=True)
    take_flag(second, quest)
    take_flag(first, quest)
    with game.world.transaction() as db:
        saved = activity_matches.match(db, instance)
        assert (saved["result"], saved["score_a"], saved["score_b"]) == (1, 2, 1)
        assert all(row["qualified"] for row in activity_matches.members(db, instance).values())
    for career in careers:
        report(career, quest)
    print(f"activity={mission_id} room={quest.activity_match.scene_class} instance={instance} winner=1 score=2:1")


def wolf_round(game, careers):
    """Catches fabricated completion, then resolves an actual wolf strike and a majority vote."""
    quest = game.missions[WOLF]
    for career in careers:
        career.accept(WOLF)
        career.commit(WOLF, False)
        assert not fields(career.request(12706), 10954)
    assigned = {}
    for career in careers:
        packets = career.request(native.WOLF_SIGNUP)
        if fields(packets, 10954):
            assigned[career.role_id] = packets
    for career in careers:
        packets = assigned.get(career.role_id) or packets_through_heartbeat(career.client)
        career.acknowledge(packets, quest.activity_match.scene_class)
    instance = careers[0].scene().instance
    assert all(career.scene().instance == instance for career in careers)
    with game.world.transaction() as db:
        roster = activity_matches.members(db, instance)
    (wolf,) = (career for career in careers if roster[career.role_id]["side"] == 1)
    victim, *voters = (career for career in careers if career is not wolf)
    wolf.clock.value += 3
    skill = game.basic_attack_for(wolf.role())
    wolf.walk(MissionArea(tuple(victim.role()[axis] for axis in "xyz"), 0.9))
    for career in careers:
        packets_through_heartbeat(career.client)
    assert fields(wolf.request(USE_SKILL, (1, skill.skill_id), (2, victim.role_id)), SHOW_DAMAGE)
    voters[0].request(play.START_MEETING)
    victim.request(play.VOTE, (1, wolf.role_id))
    voters[0].request(play.VOTE, (1, wolf.role_id))
    voters[0].request(play.VOTE, (1, voters[1].role_id))
    voters[1].request(play.VOTE, (1, wolf.role_id))
    wolf.request(play.VOTE, (1, voters[0].role_id))
    with game.world.transaction() as db:
        saved = activity_matches.match(db, instance)
        roster = activity_matches.members(db, instance)
        assert saved["result"] == 0
        assert not roster[victim.role_id]["health"] and not roster[victim.role_id]["qualified"]
        assert not roster[wolf.role_id]["health"] and roster[wolf.role_id]["qualified"]
        assert all(roster[career.role_id]["qualified"] for career in voters)
    assert victim.stage(WOLF) == missions.ACCEPTED
    victim.acknowledge(victim.request(LEAVE_COPY_SCENE), quest.npc.scene_class)
    victim.commit(WOLF, False)
    for career in (wolf, *voters):
        report(career, quest)
    print(f"activity={WOLF} room={quest.activity_match.scene_class} instance={instance} majority=2")


def test_mounted_heavenfall_void_and_mushroom_village(tmp_path):
    """Play all three native maps with real participants and isolated persisted outcomes."""
    clock = Clock(230000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "activity-matches.sqlite3", ACCOUNTS, clock=clock) as (_, game),
        ExitStack() as stack,
    ):
        players = create_players(game, game.missions[HEAVENFALL])
        careers = [stack.enter_context(selected(game, clock, account, role)) for account, role in players.items()]
        for career in careers[:2]:
            career.accept(HEAVENFALL, False)
            assert not fields(career.request(native.SIGNUP_LIST), native.SIGNUP_INFO)
        with game.world.transaction(write=True) as db:
            for career in careers[:2]:
                assert missions.accept(db, career.role_id, 8158, missions.TURNED_IN, None)
        for career in careers[:2]:
            assert fields(career.request(native.SIGNUP_LIST), native.SIGNUP_INFO)
        flag_round(game, careers[:2], HEAVENFALL)
        for career in careers[::2]:
            career.accept(VOID, False)
        build_alliances(game, careers)
        flag_round(game, careers[::2], VOID)
        wolf_round(game, careers)
