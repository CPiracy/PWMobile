"""Replay the mounted Homestead and winter visit routes over loopback TCP."""

import json
from unittest.mock import patch

from acceptance_exorcism import inventory
from acceptance_late_progression import Clock, fields, selected
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from test_global_game import ACCOUNTS, OTHER_KEY, TEST_KEY

from pwm.db import homestead, missions
from pwm.db.roles import owned_role, save_role_progression
from pwm.game import global_home_quests as work
from pwm.game import global_homestead as home
from pwm.game import local_campaign
from pwm.game.global_game import ENTER_SCENE_OK
from pwm.game.global_inventory import add_items, load_bag
from pwm.game.global_missions import MISSION_STATE_REQUEST
from pwm.protocol.catalog import command_type

CITY, HOME = 6, 87


def create_role(game, name, clock, *, level=79, account="local", chapter=None, supplies=None, guests=()):
    """Restore only the earlier chapter, access grants and explicitly named fixture supplies."""
    city = game.scenes[CITY]
    role = game.create_role(account, name, {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
    game.save_position(account, role, tuple(city.spawn), scene=city)
    with game.world.transaction(write=True) as db:
        save_role_progression(db, dict(owned_role(db, account, role), level=level))
        if chapter:
            assert missions.accept(db, role, chapter[0], chapter[1], None)
        for key, quantity in (supplies or {}).items():
            assert add_items(db, role, game.bag, key, quantity)
        if guests:
            layout = local_campaign.load(db, role, int(clock.value))
            layout.data["plot"] = {"guests": list(guests)}
            local_campaign.save(db, role, layout)
    return role


def home_guid(game, role):
    """Read the persistent binding established by the ordinary entry flow."""
    with game.world.transaction() as db:
        return homestead.personal_home(db, role)


def household(game, role, clock):
    """Read the local home state after the server's acknowledgement barrier."""
    with game.world.transaction() as db:
        return local_campaign.load(db, role, int(clock.value))


def enter_home(career, owner, guid, *, before_ack=None):
    """Enter by its true binding and confirm the exact host instance before credit."""
    (assignment,) = fields(career.request(home.ENTER_HOME, (1, guid)), 10954)
    assert (assignment[1], assignment[2], assignment[5]) == (HOME, owner, career.role_id)
    if before_ack is not None:
        key, expected = before_ack
        assert career.stage(key) == expected
    frames = career.request(ENTER_SCENE_OK, (1, 1))
    (snapshot,) = [
        command_type(home.SYNC_HOME_DATA).FromString(body) for opcode, body in frames if opcode == home.SYNC_HOME_DATA
    ]
    assert (snapshot.f1, snapshot.f2, snapshot.f3) == (2, guid, owner)
    return snapshot


def leave_home(career):
    """Return to the normal city via the native personal home exit."""
    career.acknowledge(career.request(work.LEAVE_HOME), CITY)


def operation(career, opcode, *values, response=None):
    """Send exactly one Native Global home command and check its result frame."""
    replies = career.request(opcode, *enumerate(values, 1))
    return any(message == response for message, _ in replies) if response else replies


def finish(career, key):
    """Pay an actually completed quest once."""
    assert career.stage(key) == missions.COMPLETED
    career.commit(key)
    career.commit(key, False)
    assert career.stage(key) == missions.TURNED_IN


def seed_companion(game, clock, visitor):
    """Start a harvest through TCP at a second role's real home."""
    role = create_role(
        game,
        "WinterHost",
        clock,
        account="second",
        chapter=(5558, missions.ACCEPTED),
        supplies={16021: 1, 16200: 1},
        guests=[visitor],
    )
    rule = game.home_scene.home_work.production[0]
    with selected(game, clock, role, account="second", ticket=OTHER_KEY) as career:
        guid = home_guid(game, role)
        enter_home(career, role, guid)
        assert operation(career, work.UNLOCK_ZONE, guid, rule.zone, response=work.ZONE_UNLOCKED)
        assert operation(
            career,
            work.PRODUCTION,
            guid,
            role,
            rule.guid,
            work.START_PRODUCTION,
            rule.seed,
            response=work.PRODUCTION_STATE,
        )
        leave_home(career)
    return role, guid


def play_lessons(career, guid):
    """Use all three facilities and both native Construction upgrades."""
    career.accept(5566)
    career.accept(5567)
    career.commit(5567, False)
    config = career.game.home_scene.home_work
    operations = ((5558, 5559), (5560, 5561), (5562, 5563))
    assert not operation(career, work.UNLOCK_ZONE, guid, 3, response=work.ZONE_UNLOCKED)
    assert inventory(career)[16021] == 3
    for rule, (unlock_quest, produce_quest) in zip(config.production, operations, strict=True):
        assert career.stage(unlock_quest) == missions.ACCEPTED
        assert inventory(career)[rule.seed] == 0
        assert operation(career, work.UNLOCK_ZONE, guid, rule.zone, response=work.ZONE_UNLOCKED)
        assert not operation(career, work.UNLOCK_ZONE, guid, rule.zone, response=work.ZONE_UNLOCKED)
        finish(career, unlock_quest)
        assert inventory(career)[rule.seed] == 1
        assert career.stage(produce_quest) == missions.ACCEPTED
        career.request(MISSION_STATE_REQUEST, (1, produce_quest), (2, 0), (3, missions.COMPLETED))
        career.commit(produce_quest, False)
        assert operation(
            career,
            work.PRODUCTION,
            guid,
            career.role_id,
            rule.guid,
            work.START_PRODUCTION,
            rule.seed,
            response=work.PRODUCTION_STATE,
        )
        assert inventory(career)[rule.seed] == 0
        assert not operation(
            career,
            work.PRODUCTION,
            guid,
            career.role_id,
            rule.guid,
            work.COLLECT_PRODUCTION,
            response=work.PRODUCTION_STATE,
        )
        finish(career, produce_quest)
    assert inventory(career)[16021] == 3
    assert inventory(career)[16020] == 1
    finish(career, 5566)
    assert not operation(career, work.CONSTRUCTION, guid, 24001, response=work.CONSTRUCTION_RESULT)
    career.clock.value += max(rule.duration for rule in config.production)
    for rule in config.production:
        assert operation(
            career,
            work.PRODUCTION,
            guid,
            career.role_id,
            rule.guid,
            work.COLLECT_PRODUCTION,
            response=work.PRODUCTION_STATE,
        )
        assert not operation(
            career,
            work.PRODUCTION,
            guid,
            career.role_id,
            rule.guid,
            work.COLLECT_PRODUCTION,
            response=work.PRODUCTION_STATE,
        )
    finish(career, 5567)
    assert not operation(career, work.CONSTRUCTION, guid, 24101, response=work.CONSTRUCTION_RESULT)
    for rule, key in zip(config.construction, (5564, 5565), strict=True):
        assert career.stage(key) == missions.ACCEPTED
        assert operation(career, work.CONSTRUCTION, guid, rule.previous_guid, response=work.CONSTRUCTION_RESULT)
        assert not operation(career, work.CONSTRUCTION, guid, rule.previous_guid, response=work.CONSTRUCTION_RESULT)
        finish(career, key)
    assert inventory(career)[16020] == 0
    assert household(career.game, career.role_id, career.clock).data[work.STATE_KEY]["resources"] == [80] * 3


def play_services(career, guid):
    """Advance the Workshop, geomancy, fortune, prayer and donation daily objectives."""
    game, role = career.game, career.role_id
    for key in (5568, 5571, 5572, 5573, 5574):
        career.accept(key)
        career.commit(key, False)
    assert operation(career, home.WORKSHOP_BUILD, guid, home.REDWOOD_STOOL, 1, response=home.SYNC_HOME_DATA)
    finish(career, 5568)
    assert operation(career, work.STUDY_GEOMANCY, 1, response=work.FORTUNE_EQUIPMENT)
    assert not operation(career, work.STUDY_GEOMANCY, 1, response=work.FORTUNE_EQUIPMENT)
    finish(career, 5571)
    assert operation(career, work.TELL_FORTUNE, response=work.FORTUNE_RESULT)
    finish(career, 5572)
    assert operation(career, work.PRAY, guid, response=work.PRAYER_RESULT)
    finish(career, 5573)
    with game.world.transaction() as db:
        (donor,) = (stack.guid for stack in load_bag(db, role).values() if stack.item_id == 16413)
    operation(career, work.DONATE, donor, 1)
    assert inventory(career)[16413] == 0
    finish(career, 5574)
    state = household(game, role, career.clock)
    assert state.data["home_workshop_stools"] == 1
    assert state.data[work.STATE_KEY]["contribution"] == 8
    before = state.data[work.STATE_KEY]
    leave_home(career)
    restored = enter_home(career, role, guid)
    assert (restored.f8, restored.f9, restored.f10, restored.f11) == (2, 147, 164, 167)
    assert {row.f2 for row in restored.f64} >= {602, 702, 751, 801, 851}
    assert household(game, role, career.clock).data[work.STATE_KEY] == before


def test_native_homestead_lessons_and_dailies_tcp(tmp_path):
    """Pay seventeen selected quests using real native home mutations."""
    profile = load_profile()
    clock = Clock(1797987600.0)
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
        serve_profile(profile, tmp_path / "homestead.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        player = create_role(
            game, "HomesteadLearner", clock, chapter=(5578, missions.TURNED_IN), supplies={16021: 1, 16413: 1}
        )
        host, foreign = seed_companion(game, clock, player)
        with selected(game, clock, player, account="local", ticket=TEST_KEY) as career:
            quest = game.missions[5579]
            career.walk(quest.npc.area)
            career.accept(5579)
            career.commit(5579, False)
            guid = home_guid(game, player)
            enter_home(career, player, guid, before_ack=(5579, missions.ACCEPTED))
            finish(career, 5579)
            assert inventory(career)[16021] == 3
            play_lessons(career, guid)
            career.accept(5569)
            career.accept(5570)
            leave_home(career)
            enter_home(career, host, foreign)
            career.commit(5570, False)
            seed = game.home_scene.home_work.production[0]
            assert not operation(career, work.UNLOCK_ZONE, foreign, seed.zone, response=work.ZONE_UNLOCKED)
            assert not operation(
                career,
                work.PRODUCTION,
                foreign,
                host,
                seed.guid,
                work.COLLECT_PRODUCTION,
                response=work.PRODUCTION_STATE,
            )
            assert operation(
                career,
                work.PRODUCTION,
                foreign,
                host,
                seed.guid,
                work.TAKE_HARVEST,
                response=work.PRODUCTION_STATE,
            )
            assert not operation(
                career,
                work.PRODUCTION,
                foreign,
                host,
                seed.guid,
                work.TAKE_HARVEST,
                response=work.PRODUCTION_STATE,
            )
            stored = household(game, host, clock).data[work.STATE_KEY]["production"]
            assert stored[str(seed.guid)]["taken"]
            assert household(game, player, clock).data[work.STATE_KEY]["resources"] == [80, 80, 83]
            leave_home(career)
            enter_home(career, player, guid)
            finish(career, 5569)
            finish(career, 5570)
            play_services(career, guid)
            assert all(career.stage(key) == missions.TURNED_IN for key in (*range(5558, 5575), 5579))
            print(
                json.dumps({"homestead": sorted({*range(5558, 5575), 5579}), "owner": player, "guest_home": host}),
                flush=True,
            )


def test_native_winter_visits_require_three_different_homes_tcp(tmp_path):
    """Claim the scheduled reward from the native Santa after three authorized visits."""
    profile = load_profile()
    clock = Clock(1797987600.0)
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
        serve_profile(profile, tmp_path / "winter-homes.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        player = create_role(game, "SnowFestivalGuest", clock, level=20)
        hosts = [create_role(game, f"FestivalHost{n}", clock, guests=[player] if n < 3 else ()) for n in range(4)]
        with game.world.transaction(write=True) as db:
            for host in hosts:
                homestead.assign(db, host)
        quest = game.missions[7793]
        with selected(game, clock, player, account="local", ticket=TEST_KEY) as career:
            assert home_guid(game, player) is None
            career.walk(quest.npc.area)
            clock.value = quest.offer_window.starts_at - 1
            career.accept(7793, False)
            clock.value += 1
            career.accept(7793)
            initial = career.holdings()
            enter_home(career, hosts[0], home_guid(game, hosts[0]), before_ack=(7793, missions.ACCEPTED))
            leave_home(career)
            enter_home(career, hosts[0], home_guid(game, hosts[0]))
            leave_home(career)
            assert not fields(career.request(home.ENTER_HOME, (1, home_guid(game, hosts[3]))), 10954)
            assert career.stage(7793) == missions.ACCEPTED
            enter_home(career, hosts[1], home_guid(game, hosts[1]))
            leave_home(career)
            assert career.stage(7793) == missions.ACCEPTED
            clock.value = quest.offer_window.ends_at
            enter_home(career, hosts[2], home_guid(game, hosts[2]))
            career.commit(7793, False)
            leave_home(career)
            career.commit(7793, False)
            career.walk(quest.turn_in_npc.area)
            finish(career, 7793)
            career.accept(7793, False)
            money = tuple(a - b for a, b in zip(career.holdings(), initial, strict=True))
            assert money == (quest.experience, quest.silver, 0)
            print(json.dumps({"mission": 7793, "different_hosts": hosts[:3], "reward": money}), flush=True)
