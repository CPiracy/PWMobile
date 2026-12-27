"""Play winter tasks from their shared coordinator through native server requests."""

from pathlib import Path
from unittest.mock import patch

from acceptance_anniversary import at_spawn, stock
from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock, fields
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from loopback_client import position
from protocol.fixture_fields import integer
from test_read_message_quest import packets_through_heartbeat

from pwm.config.base import read_profile_document
from pwm.db import missions
from pwm.game.global_combat import SHOW_DAMAGE, USE_SKILL
from pwm.game.global_flight import FLIGHT_DATA, LAND, TAKEOFF, practice_surface
from pwm.game.global_inventory import load_bag
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE, MissionArea
from pwm.protocol.catalog import command_type

CONFIG = Path(__file__).parents[2] / "config/acceptance"
ROOMS = {
    7739: (1262, 20545, 1),
    7745: (1263, 20547, 1),
    7751: (419, 20543, 5),
    7756: (1264, 20549, 1),
    7758: (420, 20543, 5),
}
HUNTS = {7737: 6319, 7757: 6302}
DIG, DIG_RESULT = 11611, 11488


def play_trial(career, key):
    """Enter only at the checked city gate and defeat this room's independent roster.

    Args:
        career: Connected adventurer with a current invitation.
        key: Accepted private challenge.
    """
    scene, enemy, count = ROOMS[key]
    quest = career.game.missions[key]
    room = quest.copy_scene
    assert (room.scene_class, len(room.defeat_targets)) == (scene, count)
    assert not fields(career.request(MISSION_SPECIAL_OPERATE, (1, key)), 10954)
    career.walk(room.entry_area)
    career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, key)), scene)
    actors = {npc.server_id: npc for npc in career.scene().npcs}
    for target in room.defeat_targets:
        assert actors[target].data_id == enemy
        assert career.stage(key) == missions.ACCEPTED
        replies = career.victory(actors[target], target, career.game.combat_targets[scene, target].hp)
    career.acknowledge(replies, 6)
    assert room.entry_area.contains(tuple(career.role()[axis] for axis in "xyz"))


def hunt(career, key):
    """Reject ground attacks and clear the whole personal aerial formation.

    Args:
        career: Accepted role on the festival map.
        key: One of the two airborne assignments.
    """
    scene = career.scene()
    available = career.game.open_defeat_actors[scene.class_id]
    actors = [a for a in scene.npcs if available.get(a.server_id) == key]
    assert len(actors) == 5 and {a.data_id for a in actors} == {HUNTS[key]}
    floor = practice_surface(scene.ground, actors[0].position, highest=True)
    career.walk(MissionArea(floor, 0.6))
    role = career.role()
    point = tuple(role[axis] for axis in "xyz")
    basic = career.game.basic_attack_for(role)
    assert not fields(career.request(USE_SKILL, (1, basic.skill_id), (2, actors[0].server_id)), SHOW_DAMAGE)
    request = position(point) + integer(4, scene.practice_flight.aircraft_id)
    career.client.send(TAKEOFF, request)
    assert fields(packets_through_heartbeat(career.client), FLIGHT_DATA)
    for npc in actors:
        hp = career.game.combat_targets[scene.class_id, npc.server_id].hp
        while hp > 0:
            career.clock.value += basic.effect.cooldown_ms / 1000 + 0.1
            reply = career.request(USE_SKILL, (1, basic.skill_id), (2, npc.server_id))
            damage = [row[3] for row in fields(reply, SHOW_DAMAGE) if row[1] == npc.server_id]
            assert len(damage) == 1 and damage[0] > 0, (key, npc.server_id, point)
            hp -= damage[0]
    career.client.send(LAND, request)
    assert fields(packets_through_heartbeat(career.client), FLIGHT_DATA)


def treasure(career, key):
    """Check a failed dig, three real consumptions and travel both ways.

    Args:
        career: Adventurer holding the purchased or supplied maps.
        key: Active holiday treasure task.
    """
    site = career.game.treasure_maps[25642]
    career.transfer(11)
    career.transfer(91)
    career.walk(MissionArea(tuple(site.position), site.radius), pickup=True)
    role = career.role()
    for attempt in range(3):
        with career.game.world.transaction() as db:
            guid = next(item.guid for item in load_bag(db, career.role_id).values() if item.item_id == site.item_id)
        payload = command_type(DIG)(f1=guid, f2=0, f3=role["x"], f4=role["y"], f5=role["z"])
        assert career.stage(key) == missions.ACCEPTED
        if attempt == 0:
            payload.f3 += 10
            career.client.send(DIG, payload.SerializeToString())
            assert not fields(packets_through_heartbeat(career.client), DIG_RESULT)
            payload.f3 = role["x"]
        career.client.send(DIG, payload.SerializeToString())
        assert fields(packets_through_heartbeat(career.client), DIG_RESULT)[0][1] == 1
        assert stock(career)[site.item_id] == 2 - attempt
    career.transfer(11)
    career.transfer(6)


def test_play_the_eight_winter_activities_on_one_role(tmp_path):
    """Complete each contract, check daily receipts and collect the last reward after closing.

    Args:
        tmp_path: Isolated invitation and reward storage.
    """
    schedule = read_profile_document(CONFIG / "quest-winter.toml")["winter"]["offer_window"]
    clock = Clock(schedule["starts_at"] - 3600)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "winter.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        player = game.create_role("first", "WinterSky", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        at_spawn(game, player, 6, 40)
        assert game.grant_item("first", player, 25642, 3)
        with selected(game, clock, "first", player) as career:
            contact = game.missions[7737].npc
            assert contact.data_id == 20541
            career.walk(contact.area)
            career.accept(7737, False)
            clock.value = schedule["starts_at"]
            for key in (*HUNTS, *ROOMS, 7792):
                quest = game.missions[key]
                assert quest.npc == contact == quest.turn_in_npc
                career.accept(key)
                career.commit(key, False)
                if key in HUNTS:
                    hunt(career, key)
                elif key in ROOMS:
                    play_trial(career, key)
                else:
                    treasure(career, key)
                    clock.value = schedule["ends_at"]
                assert career.stage(key) == missions.COMPLETED
                career.walk(contact.area)
                start, items = career.holdings(), stock(career)
                career.commit(key)
                career.commit(key, False)
                career.accept(key, False)
                assert career.stage(key) == missions.TURNED_IN
                delta = tuple(now - old for now, old in zip(career.holdings(), start, strict=True))
                assert delta == (quest.experience, quest.silver, quest.skill_soul)
                if key == 7758:
                    assert stock(career)[1663] == items[1663] + 1
                print({"winter": key, "reward": delta}, flush=True)
            career.accept(7737, False)
