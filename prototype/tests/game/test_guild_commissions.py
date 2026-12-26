"""Exercise guild commissions through native requests and isolated world storage."""

from contextlib import ExitStack
from dataclasses import replace
from functools import partial
from unittest.mock import patch

import pytest
import test_global_game as fixture
import test_global_practice as practice
from protocol.fixture_fields import integer
from test_personal_copy_trials import ENTER_SCENE, PUBLIC, SKILL, START, TARGETS, fields, trial_profiles

from pwm.db import guild, missions
from pwm.db.guild_commissions import paid_completions
from pwm.db.wallet import wallet_balance
from pwm.game import local_party
from pwm.game.global_combat import USE_SKILL
from pwm.game.global_game import ENTER_SCENE_OK, LEAVE_COPY_SCENE, GlobalGameServer, SceneNpc
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_OPERATE_NPC,
    MISSION_SPECIAL_OPERATE,
    MISSION_STATE,
    parse_missions,
)
from pwm.game.global_shop import SILVER_COIN
from pwm.game.global_world_time import DAY_SECONDS, world_day
from pwm.protocol.global_wire import LOGIN_RESULT

BASE = 1000
COPY = 614
ENTER_BASE = 13059
LEAVE_BASE = 11758
GIVER, RESCUE_ACTOR = 3373, 7800
MISSIONS = {"fight": 3701, "rescue": 3708}
ACCOUNTS = fixture.ACCOUNTS | {"witness": "guild-commission-witness-fixture-key"}


def commission_profiles(kind):
    """Build a test base and two mission-specific shared opponents.

    Args:
        kind: Commission objective under test.

    Returns:
        Lobby, adjacent scenes, authored mission and usable combat profile.
    """
    source, template, _, combat = trial_profiles()
    entry_model = 20312 if kind == "rescue" else 20313
    entry = SceneNpc(620, entry_model, START, 1, 1)
    source = replace(source, npcs=(entry,))
    base = replace(source, class_id=BASE, npcs=(SceneNpc(621, GIVER, START, 1, 1),), exit_to=PUBLIC)
    room = replace(
        template,
        class_id=COPY,
        personal_copy=False,
        npcs=(*template.npcs[:2], SceneNpc(RESCUE_ACTOR, 20314, template.spawn, 1, 1)),
    )
    mission = {
        "mission_id": MISSIONS[kind],
        "scene_class": BASE,
        "prerequisite_id": None,
        "npc": {"data_id": GIVER, "position": list(START), "radius": 0.25},
        "repeat_daily": True,
        "silver": 17,
        "action": {
            "guild_commission": {
                "kind": kind,
                "scene_class": COPY,
                "entry_scene": PUBLIC,
                "entry_npc": {"data_id": entry_model, "position": list(START), "radius": 0.25},
                "spawn": list(room.spawn),
                "targets": list(TARGETS[0]),
                **({"rescue_actor_id": RESCUE_ACTOR, "rescue_radius": 0.75} if kind == "rescue" else {}),
            }
        },
    }
    combat["targets"] = [
        {"scene_class": COPY, "server_id": actor, "hp": 5, "shared_respawn_ms": 7_200_000} for actor in TARGETS[0]
    ]
    return source, (base, room), mission, combat


def send(case, client, opcode, values=()):
    """Send scalar fields and collect responses before the next heartbeat.

    Args:
        case: Loopback protocol test fixture.
        client: Connected character.
        opcode: Native operation to send.
        values: Explicit scalar tags and values.

    Returns:
        Packets sent before synchronization.
    """
    client.send(opcode, b"".join(integer(field, value) for field, value in values))
    return practice.GlobalPracticeTest.replies(case, client)


def enter(case, client, opcode, destination, mission=None):
    """Enter and acknowledge the requested scene.

    Args:
        case: Loopback test fixture.
        client: Connected character.
        opcode: Native route request.
        destination: Expected scene class.
        mission: Mission ID for a quest copy request.

    Returns:
        The entry frame including the assigned instance.
    """
    arguments = () if mission is None else ((1, mission),)
    (entry,) = fields(send(case, client, opcode, arguments), ENTER_SCENE)
    assert entry[1] == destination
    send(case, client, ENTER_SCENE_OK, ((1, 1),))
    return entry


@pytest.mark.parametrize("kind", ("fight", "rescue"))
def test_guild_commission_uses_shared_damage_but_individual_payouts(tmp_path, kind):
    """Require a personal contribution, current membership and a distinct daily payout."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "guild-commission.sqlite3"
    source, extras, quest, combat = commission_profiles(kind)
    mission = quest["mission_id"]
    keys = list(ACCOUNTS.values())
    day = 200000
    tick = 1_000_000_000
    with (
        case.serve(
            source,
            extra_scenes=extras,
            quest=quest,
            combat=combat,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, scene_players=True),
            accounts=ACCOUNTS,
        ) as (web, game),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: tick),
        ExitStack() as stack,
    ):
        web.clock = lambda: day
        clients = [stack.enter_context(case.connect(game, case.ticket(web, key)[1])) for key in keys]
        role_ids = []
        for index, client in enumerate(clients, 1):
            case.take(client, LOGIN_RESULT)
            role_ids.append(case.create(client, f"GuildRole{index}"))
            case.read_scene(client, role_ids[-1])
            send(case, client, ENTER_SCENE_OK, ((1, 1),))
        first, second, passive = clients
        leader, member, outsider = role_ids
        with web.transaction(write=True) as db:
            guild.enroll_leader(db, "Commission", leader, "leader-join", day)
            group = guild.membership(db, leader)["id"]
            guild.invite(db, group, member)
            assert guild.accept(db, group, member, "second-join", day)
            party = local_party.create(db, leader)
            local_party.join(db, member, party)
            local_party.join(db, outsider, party)
        assert not fields(send(case, passive, ENTER_BASE), ENTER_SCENE)
        assert fields(send(case, first, MISSION_ACCEPT, ((1, mission),)), MISSION_ACCEPT_RESULT) == [{2: 0}]
        with web.transaction(write=True) as db:
            guild.invite(db, group, outsider)
            assert guild.accept(db, group, outsider, "third-join", day)
        entries = []
        for client in clients:
            enter(case, client, ENTER_BASE, BASE)
            assert fields(send(case, client, MISSION_ACCEPT, ((1, mission),)), MISSION_ACCEPT_RESULT)[0][2] == 1
            enter(case, client, LEAVE_BASE, PUBLIC)
            entries.append(enter(case, client, MISSION_SPECIAL_OPERATE, COPY, mission))
        assert entries[0][2] == entries[1][2] == entries[2][2]
        rescue = ((1, mission), (3, 3), (4, RESCUE_ACTOR))
        if kind == "rescue":
            assert not fields(send(case, first, MISSION_OPERATE_NPC, rescue), MISSION_STATE)
        for client, actor in zip((first, second), TARGETS[0], strict=True):
            tick += 2_000_000_000
            send(case, client, USE_SKILL, ((1, SKILL), (2, actor)))
        if kind == "rescue":
            assert not fields(send(case, passive, MISSION_OPERATE_NPC, rescue), MISSION_STATE)
            for client in (first, second):
                assert fields(send(case, client, MISSION_OPERATE_NPC, rescue), MISSION_STATE) == [
                    {1: mission, 2: 0, 3: missions.COMPLETED}
                ]
        with web.transaction(write=True) as db:
            assert [missions.mission_stage(db, key, mission) for key in role_ids] == [
                missions.COMPLETED,
                missions.COMPLETED,
                missions.ACCEPTED,
            ]
            guild.leave(db, group, member)
            guild.invite(db, group, member)
            assert guild.accept(db, group, member, "rejoined", day)
        for client in clients:
            enter(case, client, LEAVE_COPY_SCENE, PUBLIC)
            enter(case, client, ENTER_BASE, BASE)
        for client, won in zip(clients, (1, 0, 0), strict=True):
            assert fields(send(case, client, MISSION_COMMIT, ((1, mission),)), MISSION_COMMIT_RESULT) == [
                {1: mission, 2: won}
            ]
        assert fields(send(case, first, MISSION_COMMIT, ((1, mission),)), MISSION_COMMIT_RESULT) == [{1: mission, 2: 0}]
        assert fields(send(case, first, MISSION_ACCEPT, ((1, mission),)), MISSION_ACCEPT_RESULT) == [{2: 0}]
        day += DAY_SECONDS
        assert fields(send(case, first, MISSION_ACCEPT, ((1, mission),)), MISSION_ACCEPT_RESULT)[0][2] == 1
        assert not fields(send(case, first, LEAVE_BASE, ((1, COPY),)), ENTER_SCENE)
        (returned,) = fields(send(case, first, LEAVE_BASE, ((1, BASE),)), ENTER_SCENE)
        assert returned[1] == PUBLIC
        send(case, first, ENTER_SCENE_OK, ((1, 1),))
        fresh = enter(case, first, MISSION_SPECIAL_OPERATE, COPY, mission)
        assert fresh[2] != entries[0][2]
        with web.transaction() as db:
            assert [wallet_balance(db, key, SILVER_COIN, 0) for key in role_ids] == [17, 0, 0]
            assert missions.mission_stage(db, leader, mission) == missions.ACCEPTED
            assert [dict(row) for row in paid_completions(db, leader, (mission,))] == [
                {
                    "mission_id": mission,
                    "accepted_day": world_day(day - DAY_SECONDS),
                    "paid_day": world_day(day - DAY_SECONDS),
                }
            ]
            assert paid_completions(db, member, (mission,)) == []


def test_guild_commission_rejects_rescue_without_a_rescued_actor():
    """Reject an invalid rescue declaration before opening the profile."""
    _, _, mission, _ = commission_profiles("rescue")
    mission["action"]["guild_commission"].pop("rescue_actor_id")
    with pytest.raises(ValueError, match="rescue"):
        parse_missions(mission)


def test_guild_clear_does_not_inherit_another_roster_or_clear_after_reconnect(tmp_path):
    """Finish only the exact room's full roster and keep its paid proof after restart."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "guild-clear.sqlite3"
    source, extras, quest, combat = commission_profiles("fight")
    base, room = extras
    objective = quest["action"]["guild_commission"]
    key = 4004
    quest.update(mission_id=key, can_abandon=True)
    objective.update(
        kind="clear",
        entry_scene=BASE,
        entry_npc=quest["npc"],
        daily_quota=1,
    )
    serve = partial(
        case.serve,
        source,
        extra_scenes=(base, replace(room, exit_to=BASE)),
        quest=quest,
        combat=combat,
        starting_stats=fixture.LAB_STARTING_STATS,
        game_factory=partial(GlobalGameServer, scene_players=True),
    )
    day = 200000
    tick = 1_000_000_000
    with serve() as (web, game), patch("pwm.game.global_game.time_ns", side_effect=lambda: tick), ExitStack() as stack:
        web.clock = lambda: day
        clients = [
            stack.enter_context(case.connect(game, case.ticket(web, key)[1]))
            for key in (fixture.TEST_KEY, fixture.OTHER_KEY)
        ]
        role_ids = []
        rooms = []
        for index, client in enumerate(clients, 1):
            case.take(client, LOGIN_RESULT)
            role_ids.append(case.create(client, f"ClearRole{index}"))
            case.read_scene(client, role_ids[-1])
            send(case, client, ENTER_SCENE_OK, ((1, 1),))
        first, second = role_ids
        with web.transaction(write=True) as db:
            guild.enroll_leader(db, "Clear", first, "first", day)
            group = guild.membership(db, first)["id"]
            guild.invite(db, group, second)
            assert guild.accept(db, group, second, "second", day)
            party = local_party.create(db, first)
            local_party.join(db, second, party)
        for client in clients:
            enter(case, client, ENTER_BASE, BASE)
            assert fields(send(case, client, MISSION_ACCEPT, ((1, key),)), MISSION_ACCEPT_RESULT)[0][2] == 1
            rooms.append(enter(case, client, MISSION_SPECIAL_OPERATE, COPY, key)[2])
        assert rooms[0] != rooms[1]
        for client, actor in zip(clients, TARGETS[0], strict=True):
            tick += 2_000_000_000
            send(case, client, USE_SKILL, ((1, SKILL), (2, actor)))
        with web.transaction() as db:
            assert [missions.mission_stage(db, role, key) for role in role_ids] == [missions.ACCEPTED] * 2

    with serve() as (web, game), patch("pwm.game.global_game.time_ns", side_effect=lambda: tick):
        web.clock = lambda: day
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, LOGIN_RESULT)
            client.send(11271, integer(1, first))
            case.take(client, 12354)
            case.read_scene(client, first, class_id=COPY)
            send(case, client, ENTER_SCENE_OK, ((1, 1),))
            tick += 2_000_000_000
            packets = send(case, client, USE_SKILL, ((1, SKILL), (2, TARGETS[0][1])))
            result = fields(packets, MISSION_STATE)
            for _ in range(8):
                if result:
                    break
                result = fields(practice.GlobalPracticeTest.replies(case, client), MISSION_STATE)
            assert result == [{1: key, 2: 0, 3: missions.COMPLETED}]
            enter(case, client, LEAVE_COPY_SCENE, BASE)
            assert fields(send(case, client, MISSION_COMMIT, ((1, key),)), MISSION_COMMIT_RESULT) == [{1: key, 2: 1}]
            assert fields(send(case, client, MISSION_COMMIT, ((1, key),)), MISSION_COMMIT_RESULT) == [{1: key, 2: 0}]
            assert fields(send(case, client, MISSION_ACCEPT, ((1, key),)), MISSION_ACCEPT_RESULT) == [{2: 0}]
        with web.transaction() as db:
            assert [dict(row) for row in paid_completions(db, first, (key,))] == [
                {"mission_id": key, "accepted_day": world_day(day), "paid_day": world_day(day)}
            ]
            assert paid_completions(db, second, (key,)) == []
            assert [wallet_balance(db, role, SILVER_COIN, 0) for role in role_ids] == [17, 0]


def test_paid_commission_credits_only_the_guild_enrolled_apprentice(tmp_path):
    """Require a paid commission and retain its original guild enrollment identity."""
    from pwm.config.models import Settings
    from pwm.game import local_mentor

    case = fixture.GlobalGameTest()
    case.database = tmp_path / "mentor-guild.sqlite3"
    source, extras, quest, combat = commission_profiles("fight")
    order, lesson = quest["mission_id"], 5261
    mentor_task = {
        "mission_id": lesson,
        "prerequisite_id": None,
        "scene_class": PUBLIC,
        "npc": {"data_id": source.npcs[0].data_id, "position": list(START), "radius": 0.25},
        "repeat_daily": True,
        "silver": 11,
        "action": {"mentor_result": {"kind": "guild_commission", "count": 1}},
    }
    settings = Settings.model_validate({"game": {"mentor": {"mentor_min_level": 1, "missions": [lesson]}}})
    tick = 1_000_000_000
    day = 200000
    with (
        case.serve(
            source,
            extra_scenes=extras,
            quest=[quest, mentor_task],
            combat=combat,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, scene_players=True),
            settings=settings,
        ) as (web, game),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: tick),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        web.clock = lambda: day
        case.take(client, LOGIN_RESULT)
        student = case.create(client, "GuildLearner")
        case.read_scene(client, student)
        send(case, client, ENTER_SCENE_OK, ((1, 1),))
        mentor = game.create_role("second", "GuildTeacher", {2: 0, 3: 1}, [])["id"]
        with web.transaction(write=True) as db:
            guild.enroll_leader(db, "Lesson Guild", student, "guild-lesson", day)
            offered = local_mentor.apply(
                db,
                game,
                game.mentor,
                "second",
                mentor,
                {"action": "invite", "apprentice_id": student, "request_key": "learning"},
            )
            pair = offered["relationships"][0]["id"]
            local_mentor.apply(db, game, game.mentor, "local", student, {"action": "consent", "relationship_id": pair})
            offered = local_mentor.apply(
                db,
                game,
                game.mentor,
                "second",
                mentor,
                {"action": "offer", "relationship_id": pair, "mission_id": lesson, "request_key": "assignment"},
            )
            offer = offered["offers"][0]["id"]
            local_mentor.apply(db, game, game.mentor, "local", student, {"action": "enroll", "offer_id": offer})
        enter(case, client, ENTER_BASE, BASE)
        assert fields(send(case, client, MISSION_ACCEPT, ((1, order),)), MISSION_ACCEPT_RESULT)[0][2] == 1
        enter(case, client, LEAVE_BASE, PUBLIC)
        enter(case, client, MISSION_SPECIAL_OPERATE, COPY, order)
        for target in TARGETS[0]:
            tick += 2_000_000_000
            send(case, client, USE_SKILL, ((1, SKILL), (2, target)))
        with web.transaction() as db:
            assert missions.mission_stage(db, student, order) == missions.COMPLETED
            assert missions.active_objective_count(db, student, lesson) == 0
        enter(case, client, LEAVE_COPY_SCENE, PUBLIC)
        enter(case, client, ENTER_BASE, BASE)
        assert fields(send(case, client, MISSION_COMMIT, ((1, order),)), MISSION_COMMIT_RESULT) == [{1: order, 2: 1}]
        assert fields(send(case, client, MISSION_COMMIT, ((1, order),)), MISSION_COMMIT_RESULT) == [{1: order, 2: 0}]
        with web.transaction() as db:
            assert missions.mission_stage(db, student, lesson) == missions.COMPLETED
            assert missions.mission_stage(db, mentor, lesson) is None
            assert (lesson, missions.COMPLETED, 1) in [tuple(row) for row in missions.snapshot(db, student)]
        enter(case, client, LEAVE_BASE, PUBLIC)
        assert fields(send(case, client, MISSION_COMMIT, ((1, lesson),)), MISSION_COMMIT_RESULT) == [{1: lesson, 2: 1}]
        with web.transaction() as db:
            assert wallet_balance(db, student, SILVER_COIN, 0) == 28
