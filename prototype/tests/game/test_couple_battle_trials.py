"""Verify jointly earned battles over two authenticated native connections."""

import os
from dataclasses import replace
from functools import partial
from pathlib import Path
from unittest.mock import patch

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
import test_mission_trials as trial_fixture
from acceptance_late_progression import Clock
from acceptance_profile import load_profile, serve_profile
from protocol.fixture_fields import integer
from test_couple_gesture_trials import connect_partner
from test_g2_activity_routes_tcp import accept, report
from test_mission_movement_route import assign

from pwm.config.base import read_profile_document
from pwm.db import missions, partners, party, roles
from pwm.game.global_combat import SHOW_DAMAGE, USE_SKILL, load_shared_spawns
from pwm.game.global_game import LEAVE_COPY_SCENE, GlobalGameServer
from pwm.game.global_missions import MISSION_ABANDON, MISSION_ACCEPT, MISSION_COMMIT, MISSION_SPECIAL_OPERATE
from pwm.game.global_shop import SILVER_COIN, wallet_balance

LEFT, RIGHT = 7759, 7761
ATTACK = 42001


def paired_battle():
    """Configure two independently accepted missions to share one private roster."""
    return [
        {
            "mission_id": mission,
            "scene_class": trial_fixture.PUBLIC,
            "npc": trial_fixture.CONTACT,
            "prerequisite_id": None,
            "paired_mission_id": peer,
            "repeat_daily": True,
            "can_abandon": True,
            "silver": 11,
            "action": {
                "copy_scene": {
                    "scene_class": trial_fixture.ROOM,
                    "min_level": 1,
                    "profession": 1,
                    "excluded_missions": [],
                    "return_position": list(trial_fixture.POINT),
                    "defeat_targets": [trial_fixture.ENEMY1],
                }
            },
        }
        for mission, peer in ((LEFT, RIGHT), (RIGHT, LEFT))
    ]


def attack(case, client, enemy, *, skill=ATTACK):
    """Send an ordinary checked character attack and wait for the handler."""
    client.send(USE_SKILL, integer(1, skill) + integer(2, enemy))
    case.barrier(client)


def admit(case, client, game, account, role, key, destination):
    """Enter, read the durable private instance number and acknowledge it."""
    client.send(MISSION_SPECIAL_OPERATE, integer(1, key))
    packet = case.reply(client, 10954)
    assert packet[1] == destination
    instance = packet[2]
    assert instance > 1
    assert game.role(account, role)["scene_instance"] == instance
    case.reply(client, 12507)
    client.send(10276, integer(1, 1))
    case.barrier(client)
    return instance


def test_native_couple_battle_requires_two_acceptances_and_two_contributors():
    """Authorize the room only for spouses and leave the last hit to a contributing partner."""
    sender, case = walk_fixture.ArrivalWalkTest(), trial_fixture.TimedEncounterConnectionTest()
    case.setUp()
    clock = Clock(2_000_000_000)
    template = replace(
        trial_fixture.COPY, personal_copy=False, exit_position=trial_fixture.POINT, npcs=(trial_fixture.COPY.npcs[1],)
    )
    combat = trial_fixture.combat(LEFT, RIGHT)
    combat["targets"] = [
        {"scene_class": trial_fixture.ROOM, "server_id": trial_fixture.ENEMY1, "hp": 5, "shared_respawn_ms": 86400000}
    ]
    try:
        with case.serve(
            trial_fixture.SOURCE,
            extra_scenes=(template,),
            quest=paired_battle(),
            starting_stats=fixture.LAB_STARTING_STATS,
            combat=combat,
            game_factory=partial(GlobalGameServer, scene_players=True),
        ) as (web, game):
            web.clock = clock
            left = case.role(game, "CoupleLeft")
            right = game.create_role("second", "CoupleRight", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            enemy = trial_fixture.ENEMY1
            with web.transaction(write=True) as db:
                team = party.create(db, left, None)
                party.join(db, left, team, "couple-test-leader")
                party.join(db, right, team, "couple-test-member")
            with (
                connect_partner(sender, web, game, left, trial_fixture.PUBLIC, ticket_key=fixture.TEST_KEY) as one,
                connect_partner(sender, web, game, right, trial_fixture.PUBLIC, ticket_key=fixture.OTHER_KEY) as two,
            ):
                one.send(MISSION_ACCEPT, integer(1, LEFT))
                assert sender.reply(one, 10482) == {2: 0}
                with web.transaction(write=True) as db:
                    partners.propose(db, left, right, clock.value + 60)
                    offer = partners.incoming(db, left, right, clock.value)
                    partners.accept(db, offer.id, left, right, int(clock.value))
                accept(sender, one, LEFT)
                one.send(MISSION_SPECIAL_OPERATE, integer(1, LEFT))
                sender.barrier(one)
                assert game.role("local", left)["scene_class"] == trial_fixture.PUBLIC
                two.send(MISSION_ACCEPT, integer(1, LEFT))
                assert sender.reply(two, 10482) == {2: 0}
                accept(sender, two, RIGHT)
                instance = admit(sender, one, game, "local", left, LEFT, trial_fixture.ROOM)
                attack(sender, one, enemy)
                with web.transaction() as db:
                    assert not load_shared_spawns(db, trial_fixture.ROOM, instance)
                assert admit(sender, two, game, "second", right, RIGHT, trial_fixture.ROOM) == instance

                one.send(USE_SKILL, integer(1, ATTACK) + integer(2, enemy))
                assert sender.reply(one, SHOW_DAMAGE)[3] == 4
                attack(sender, one, enemy)
                assert case.stage(game, left, LEFT) == missions.ACCEPTED
                assert case.stage(game, right, RIGHT) == missions.ACCEPTED
                two.send(USE_SKILL, integer(1, ATTACK) + integer(2, enemy))
                assert sender.reply(two, SHOW_DAMAGE)[3] == 1
                sender.barrier(two)
                assert case.stage(game, left, LEFT) == missions.COMPLETED
                assert case.stage(game, right, RIGHT) == missions.COMPLETED
                for client, role, key in ((one, left, LEFT), (two, right, RIGHT)):
                    client.send(MISSION_COMMIT, integer(1, key))
                    assert sender.reply(client, 12550) == {1: key, 2: 0}
                    client.send(LEAVE_COPY_SCENE)
                    assign(sender, client, role, trial_fixture.PUBLIC)
                    report(sender, client, key)
                    client.send(MISSION_COMMIT, integer(1, key))
                    assert sender.reply(client, 12550) == {1: key, 2: 0}
                    with web.transaction() as db:
                        assert wallet_balance(db, role, SILVER_COIN, 0) == 11
                clock.value += 86400
                accept(sender, one, LEFT)
                accept(sender, two, RIGHT)
                new_instance = admit(sender, one, game, "local", left, LEFT, trial_fixture.ROOM)
                assert new_instance != instance
                assert admit(sender, two, game, "second", right, RIGHT, trial_fixture.ROOM) == new_instance
                with web.transaction() as db:
                    assert not load_shared_spawns(db, trial_fixture.ROOM, new_instance)
                two.send(LEAVE_COPY_SCENE)
                assign(sender, two, right, trial_fixture.PUBLIC)
                two.send(MISSION_ABANDON, integer(1, RIGHT))
                assert sender.reply(two, 11347) == {1: RIGHT, 2: 1}
                first_room = game.role("local", left)
                assert first_room["scene_instance"] == new_instance
                attack(sender, one, enemy)
                with web.transaction() as db:
                    assert not load_shared_spawns(db, trial_fixture.ROOM, new_instance)
                one.send(LEAVE_COPY_SCENE)
                assign(sender, one, left, trial_fixture.PUBLIC)
                accept(sender, two, RIGHT)
                retry = admit(sender, one, game, "local", left, LEFT, trial_fixture.ROOM)
                assert retry not in (instance, new_instance)
                assert admit(sender, two, game, "second", right, RIGHT, trial_fixture.ROOM) == retry
    finally:
        case.doCleanups()


PACK = Path(__file__).resolve().parents[2] / "config/acceptance/quest-couple-battles.toml"
ARENAS = (
    (4, 301, (7759, 7761), 3495, (3491,)),
    (93, 302, (7786, 7786), 3495, (3491,)),
    (38, 303, (7787, 7787), 3496, (3492,)),
    (11, 304, (7762, 7764), 3496, (3492,)),
    (91, 305, (7760, 7763), 3497, (3493, 3494)),
    (6, 306, (7788, 7788), 3497, (3493, 3494)),
)


@pytest.mark.parametrize(("public", "private", "keys", "giver", "bosses"), ARENAS)
def test_daily_battle_packs_name_each_native_entrance_and_shared_roster(public, private, keys, giver, bosses):
    """Cover every server entry and keep actor model IDs separate from quest IDs."""
    pack = read_profile_document(PACK)
    rows = {entry["mission_id"]: entry for entry in pack["missions"]}
    configured = {(actor["scene_class"], actor["server_id"]): actor for actor in pack["actors"]}
    targets = {actor["server_id"] for actor in pack["combat_targets"] if actor["scene_class"] == private}
    for key, peer in zip(keys, reversed(keys), strict=True):
        row = rows[key]
        assert row["paired_mission_id"] == peer
        assert row["native_copy"] == [public, giver, private]
        assert set(row["action"]["copy_scene"]["defeat_targets"]) == targets
    assert tuple(sorted(configured[private, actor]["data_id"] for actor in targets)) == bosses


@pytest.fixture(scope="module")
def battle_world():
    """Mount the selected world and combat layers once for isolated role databases."""
    selected = os.environ.get("PWM_COUPLE_BATTLE_PROFILE")
    if selected is None:
        pytest.skip("composed couple battle profile was not selected")
    with pytest.MonkeyPatch.context() as settings:
        settings.setenv("PWM_ACCEPTANCE_PROFILE", selected)
        return load_profile()


def create_spouse(game, account, name):
    """Create a test character whose normal ranged attack can reach the copy roster."""
    return game.create_role(account, name, {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]


def seed_native_entrance(web, game, role_ids, public, keys, clock):
    """Prepare a marriage and the source locations without performing any quest action."""
    left, right = role_ids
    scene = game.scenes[public]
    with web.transaction(write=True) as db:
        partners.propose(db, left, right, clock.value + 60)
        offer = partners.incoming(db, left, right, clock.value)
        partners.accept(db, offer.id, left, right, int(clock.value))
        for account, role, key in zip(("local", "second"), role_ids, keys, strict=True):
            point = game.missions[key].npc.area.position
            assert roles.update_role_position(db, account, role, point, scene, scene.ground_profile) == 1


def actor_hp(web, room, instance, actor, initial):
    """Read shared combat progress after a network request."""
    with web.transaction() as db:
        state = load_shared_spawns(db, room, instance).get(actor)
        return state.hp if state is not None else initial


def finish_joint_roster(sender, web, game, one, two, room, instance, roster, clock):
    """Use a real skill from each spouse and verify each committed defeat."""
    for index, actor in enumerate(roster):
        target = game.combat_targets[room, actor]
        attack_client = one if index else two
        hp = actor_hp(web, room, instance, actor, target.hp)
        for _ in range((hp + 19) // 20 + 1):
            if hp == 0:
                break
            clock.value += 1.1
            attack(sender, attack_client, actor, skill=50101)
            after = actor_hp(web, room, instance, actor, target.hp)
            assert after < hp
            hp = after
        assert hp == 0


@pytest.mark.parametrize(("public", "room", "keys", "giver", "bosses"), ARENAS)
def test_mounted_couple_battle_and_manual_returns(tmp_path, battle_world, public, room, keys, giver, bosses):
    """Complete each native roster with its two assigned spouses and report separately."""
    database = tmp_path / "couple-battle.sqlite3"
    sender = walk_fixture.ArrivalWalkTest()
    clock = Clock(2_000_000_000)
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(battle_world, database, fixture.ACCOUNTS, clock=clock) as (web, game),
    ):
        left = create_spouse(game, "local", "MountedLeft")
        right = create_spouse(game, "second", "MountedRight")
        seed_native_entrance(web, game, (left, right), public, keys, clock)
        with (
            connect_partner(sender, web, game, left, public, ticket_key=fixture.TEST_KEY) as one,
            connect_partner(sender, web, game, right, public, ticket_key=fixture.OTHER_KEY) as two,
        ):
            assert game.missions[keys[0]].npc.data_id == giver
            accept(sender, one, keys[0])
            accept(sender, two, keys[1])
            instance = admit(sender, one, game, "local", left, keys[0], room)
            assert admit(sender, two, game, "second", right, keys[1], room) == instance
            roster = game.missions[keys[0]].copy_scene.defeat_targets
            assert tuple(actor.data_id for actor in game.scenes[room].npcs if actor.server_id in roster) == bosses
            actor = roster[0]
            target = game.combat_targets[room, actor]
            clock.value += 1.1
            attack(sender, one, actor, skill=50101)
            assert 0 < actor_hp(web, room, instance, actor, target.hp) < target.hp
            finish_joint_roster(sender, web, game, one, two, room, instance, roster, clock)
            for client, role, key in zip((one, two), (left, right), keys, strict=True):
                assert trial_fixture.TimedEncounterConnectionTest.stage(game, role, key) == missions.COMPLETED
                client.send(LEAVE_COPY_SCENE)
                assign(sender, client, role, public)
                report(sender, client, key)
                client.send(MISSION_COMMIT, integer(1, key))
                assert sender.reply(client, 12550) == {1: key, 2: 0}


def test_couple_battle_restarts_in_same_copy_and_keeps_both_assignments(tmp_path, battle_world):
    """Keep the original room, damaged boss and contribution through a server restart."""
    database = tmp_path / "couple-restart.sqlite3"
    sender = walk_fixture.ArrivalWalkTest()
    clock = Clock(2_000_000_000)
    public, room, keys, _, _ = ARENAS[0]
    with patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)):
        with serve_profile(battle_world, database, fixture.ACCOUNTS, clock=clock) as (web, game):
            left = create_spouse(game, "local", "RestartLeft")
            right = create_spouse(game, "second", "RestartRight")
            seed_native_entrance(web, game, (left, right), public, keys, clock)
            with (
                connect_partner(sender, web, game, left, public, ticket_key=fixture.TEST_KEY) as one,
                connect_partner(sender, web, game, right, public, ticket_key=fixture.OTHER_KEY) as two,
            ):
                accept(sender, one, keys[0])
                accept(sender, two, keys[1])
                instance = admit(sender, one, game, "local", left, keys[0], room)
                assert admit(sender, two, game, "second", right, keys[1], room) == instance
                roster = game.missions[keys[0]].copy_scene.defeat_targets
                actor = roster[0]
                target = game.combat_targets[room, actor]
                attack(sender, one, actor, skill=50101)
                damaged = actor_hp(web, room, instance, actor, target.hp)
                assert 0 < damaged < target.hp
        with serve_profile(battle_world, database, fixture.ACCOUNTS, clock=clock) as (web, game):
            with (
                connect_partner(sender, web, game, left, room, ticket_key=fixture.TEST_KEY, instance=instance) as one,
                connect_partner(sender, web, game, right, room, ticket_key=fixture.OTHER_KEY, instance=instance) as two,
            ):
                assert actor_hp(web, room, instance, actor, target.hp) == damaged
                finish_joint_roster(sender, web, game, one, two, room, instance, roster, clock)
                assert trial_fixture.TimedEncounterConnectionTest.stage(game, left, keys[0]) == missions.COMPLETED
                assert trial_fixture.TimedEncounterConnectionTest.stage(game, right, keys[1]) == missions.COMPLETED
