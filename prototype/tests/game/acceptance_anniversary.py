"""Play the complete anniversary calendar on the configured listener with a virtual clock."""

from collections import Counter
from pathlib import Path
from unittest.mock import patch

from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from protocol.fixture_fields import integer
from sqlalchemy import text
from test_read_message_quest import state_updates

from pwm.config.base import read_profile_document
from pwm.db import missions, roles
from pwm.game.global_fireworks import LAUNCH, SHOW, WATCH
from pwm.game.global_inventory import load_bag
from pwm.game.global_world_time import DAY_SECONDS
from pwm.protocol.catalog import command_type

PACK = Path(__file__).parents[2] / "config/acceptance/quest-anniversary.toml"


def stock(career):
    """Count all acquired stacks independent of their inventory slots.

    Args:
        career: Connected player after a heartbeat.

    Returns:
        Total inventory quantities by item.
    """
    with career.game.world.transaction() as db:
        result = Counter()
        for item in load_bag(db, career.role_id).values():
            result[item.item_id] += item.quantity
        return result


def at_spawn(game, role, scene_id, level=20):
    """Install a test entry on an existing public spawn without writing any quest.

    Args:
        game: Active loopback server.
        role: Disconnected player.
        scene_id: Mounted public scene.
        level: Test level for the next login.
    """
    scene = game.scenes[scene_id]
    with game.world.transaction(write=True) as db:
        assert roles.update_role_position(db, "first", role, scene.spawn, scene, scene.ground_profile)
        db.execute(
            text("UPDATE global_role_stats SET level = :level WHERE character_id = :role"),
            {"role": role, "level": level},
        )


def perform_show(career, key, opcode):
    """Walk both legs and leave one native show ready for manual turn-in.

    Args:
        career: Player at the beginning of a city visit.
        key: Current local assignment.
        opcode: Native observation or launch request.
    """
    quest, actor = career.game.fireworks[career.scene().class_id, opcode]
    assert quest.mission_id == key
    career.walk(quest.npc.area)
    career.accept(key)
    career.commit(key, False)
    career.walk(actor.area)
    request = ((1, 1), (2, quest.fireworks.effects[-1])) if opcode == LAUNCH else ()
    packets = career.request(opcode, *request)
    shown = [command_type(SHOW).FromString(body) for code, body in packets if code == SHOW]
    assert len(shown) == 1 and shown[0].f1 == 1 and shown[0].f2 in quest.fireworks.effects
    assert career.stage(key) == missions.COMPLETED
    assert all(code != SHOW for code, _ in career.request(opcode, *request))
    career.walk(quest.turn_in_npc.area)


def settle(career, key):
    """Require one real bundle and reject immediate reward replay.

    Args:
        career: Player back at the host.
        key: Reportable assignment.
    """
    before = stock(career)
    career.commit(key)
    career.commit(key, False)
    assert career.stage(key) == missions.TURNED_IN
    assert stock(career) - before == Counter(dict(career.game.missions[key].items))


def test_anniversary_letter_and_twelve_city_assignments(tmp_path):
    """Check all paired routes, level, re-entry, next day, expiry and restart."""
    pack = read_profile_document(PACK)
    clock = Clock(pack["starts_at"] + 600)
    database = tmp_path / "anniversary.sqlite3"
    profile = load_profile()
    letter = pack["letter_id"]
    sites = pack["locations"]
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game),
    ):
        role = game.create_role("first", "NewYear", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        at_spawn(game, role, pack["letter_scene"], 19)
        with selected(game, clock, "first", role) as career:
            assert career.stage(letter) is None
        at_spawn(game, role, pack["letter_scene"])
        with selected(game, clock, "first", role) as career:
            assert career.stage(letter) == missions.ACCEPTED
            state = integer(1, letter) + integer(2, 0) + integer(3, missions.COMPLETED)
            assert state_updates(career.client, state, state) == [{1: letter, 2: 0, 3: missions.COMPLETED}]
            career.commit(letter)
            career.commit(letter, False)
        first = sites[0]["launch"]
        at_spawn(game, role, sites[0]["scene"])
        with selected(game, clock, "first", role) as career:
            career.walk(game.missions[first].npc.area)
            career.accept(first, False)
            clock.value += DAY_SECONDS
        for site in sites:
            at_spawn(game, role, site["scene"])
            with selected(game, clock, "first", role) as career:
                for kind, command in (("launch", LAUNCH), ("watch", WATCH)):
                    key = site[kind]
                    perform_show(career, key, command)
                    settle(career, key)
                    career.accept(key, False)
        clock.value += DAY_SECONDS
        at_spawn(game, role, sites[0]["scene"])
        with selected(game, clock, "first", role) as career:
            perform_show(career, first, LAUNCH)
            previous = stock(career)
    clock.value = pack["starts_at"] + pack["days"] * DAY_SECONDS
    with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game):
        with selected(game, clock, "first", role) as career:
            assert career.stage(letter) == missions.TURNED_IN
            assert career.stage(first) == missions.COMPLETED
            assert stock(career) == previous
            settle(career, first)
            career.accept(sites[0]["watch"], False)
            clock.value += DAY_SECONDS
            career.accept(first, False)
