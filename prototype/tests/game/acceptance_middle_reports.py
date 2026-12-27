"""Play midlevel reports and their prerequisite fights, trade and workshop."""

import json
import os
import sqlite3
from collections import deque
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from acceptance_late_progression import ACCOUNTS, ROLE_ID, Clock, fields, mount_training_gem, selected
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from acceptance_rank_ladder import private_fight

from pwm.config.mission_trade_cycle import entry_offer
from pwm.db import missions
from pwm.game.global_ground_items import DROP_ITEM_INFO, PICKUP_ITEM, PICKUP_RESULT
from pwm.game.global_inventory import load_bag

REPORTS = (745, 691, 796, 1954, 795, 7533, 7534, 7535, 7581, 7632, 7683)


def travel(career, destination):
    """Follow a shortest sequence of actual public Feitian links."""
    origin = career.scene().class_id
    visits, pending = {origin: ()}, deque([origin])
    while pending and destination not in visits:
        scene = pending.popleft()
        for route in career.game.scenes[scene].feitian_routes:
            target = route.destination_scene
            if target not in visits:
                visits[target] = (*visits[scene], target)
                pending.append(target)
    assert destination in visits, (origin, destination)
    for step in visits[destination]:
        career.transfer(step)


def dialogues(career, *keys):
    """Walk and complete the configured ordinary conversations."""
    for key in keys:
        if career.stage(key) != missions.TURNED_IN:
            career.finish(key)


def private_patrol(career, key=690):
    """Clear every distinct role-owned target, then report once.

    Args:
        career: Logged-in visitor receiving personal battle targets.
        key: Public hunt requiring one defeat of each opponent.
    """
    quest, scene = career.game.missions[key], career.scene()
    career.walk(quest.npc.area)
    career.accept(key)
    targets = [
        actor for actor in scene.npcs if career.game.open_defeat_actors[scene.class_id].get(actor.server_id) == key
    ]
    assert len(targets) == quest.loot.count
    for actor in targets:
        career.victory(actor, actor.server_id, career.game.combat_targets[scene.class_id, actor.server_id].hp)
    assert career.stage(key) == missions.COMPLETED
    career.finish(key)


def inventory_count(career, item_id):
    """Count one item in the active visitor's inventory.

    Args:
        career: Logged-in visitor whose holdings are checked.
        item_id: Template of the quest supply.

    Returns:
        Total quantity across all bag stacks.
    """
    with career.game.world.transaction() as connection:
        return sum(item.quantity for item in load_bag(connection, career.role_id).values() if item.item_id == item_id)


def collect_drops(career, quest):
    """Collect only the configured combat loot for the active mission.

    Several actors can share a template while dropping different items.

    Args:
        career: Logged-in visitor at the original giver.
        quest: Accepted pickup quest with the source template and required item.
    """
    scene = career.scene()
    source = quest.item_operation
    (actor_id,) = (
        actor.server_id
        for actor in scene.npcs
        if actor.data_id == source.source_id
        and (target := career.game.combat_targets.get((scene.class_id, actor.server_id)))
        and target.shared_respawn_ms is not None
        and target.victory_drop is not None
        and target.victory_drop.item_id == source.item_id
    )
    previous = inventory_count(career, source.item_id)
    for _ in range(source.count):
        if career.stage(quest.mission_id) == missions.COMPLETED:
            break
        packets = career.victory(*career.shared_target(actor_id, respawn=True))
        (drop,) = (row[1] for row in fields(packets, DROP_ITEM_INFO) if row[3] == source.item_id)
        assert fields(career.request(PICKUP_ITEM, (1, drop)), PICKUP_RESULT) == [{1: drop, 2: 0}]
        if inventory_count(career, source.item_id) < previous + source.count:
            assert career.stage(quest.mission_id) == missions.ACCEPTED
    assert career.stage(quest.mission_id) == missions.COMPLETED
    assert inventory_count(career, source.item_id) >= previous + source.count


def pickups(career):
    """Earn enough real shared combat drops for mission 7514.

    Args:
        career: Authenticated player on the middle chapter route.
    """
    key = 7514
    quest = career.game.missions[key]
    career.walk(quest.npc.area)
    career.accept(key)
    collect_drops(career, quest)
    career.finish(key)


def level_report(career, key):
    """Accept an earned branch, train if needed, and submit at the exact contact."""
    quest = career.game.missions[key]
    travel(career, quest.npc.scene_class)
    career.walk(quest.npc.area)
    career.accept(key)
    if career.role()["level"] < quest.reach_level:
        career.commit(key, False)
        travel(career, 34)
        career.train(quest.reach_level)
    travel(career, quest.turn_in_npc.scene_class)
    career.walk(quest.turn_in_npc.area)
    before = career.holdings()
    items = {item_id: inventory_count(career, item_id) for item_id, _ in quest.items}
    career.commit(key)
    career.commit(key, False)
    assert career.stage(key) == missions.TURNED_IN
    assert tuple(after - previous for previous, after in zip(before, career.holdings(), strict=True)) == (
        quest.experience,
        quest.silver,
        quest.skill_soul,
    )
    for item_id, quantity in quest.items:
        assert inventory_count(career, item_id) == items[item_id] + quantity
    print(
        json.dumps({"mission": key, "level": career.role()["level"], "turn_in_scene": career.scene().class_id}),
        flush=True,
    )


def trading_day(career):
    """Wait in the test calendar for the native rotation that unlocks 7335."""
    office = career.game.trade_office
    for _ in office.cycle.variants:
        moment, day = office._calendar_time()
        offer = entry_offer(office.cycle, ROLE_ID, career.role()["level"], moment, None, day=day)
        if offer.root_mission_id == 7301:
            career.paperclip()
            return
        career.clock.value += 86400
    raise AssertionError("The live calendar does not offer the required trading cycle")


def complete_report_routes(career):
    """Use each ordinary report as soon as its equipped branch is ready."""
    travel(career, 38)
    dialogues(career, 689)
    private_patrol(career)
    lesson = career.game.missions[745]
    career.walk(lesson.npc.area)
    career.accept(745)
    career.commit(745, False)
    mount_training_gem(career)
    career.finish(745)
    level_report(career, 691)

    travel(career, 11)
    dialogues(career, 734, 736, 737, 739, 740, 742, 743, 753, 757, 758, 760, 764, 765, 767, 768, 769, 773)
    private_fight(career, 774)
    level_report(career, 796)

    travel(career, 11)
    dialogues(career, 456, 558, 586, 671, 678, 754, 755, 790, 793, 1954)
    level_report(career, 795)

    travel(career, 11)
    dialogues(career, 5576, 7345, 7350, 7359, 7361, 7503, 7506, 7511, 7512, 7513)
    pickups(career)
    level_report(career, 7533)

    travel(career, 6)
    trading_day(career)
    travel(career, 11)
    dialogues(career, 7335, 7337, 7339, 7527, 7532)
    level_report(career, 7534)
    travel(career, 11)
    dialogues(career, 7563, 7566)
    level_report(career, 7535)

    travel(career, 11)
    dialogues(career, 7555, 7557, 7562, 7567, 7571, 7573, 7575, 7577, 7579, 7580)
    level_report(career, 7581)
    travel(career, 11)
    dialogues(career, 7606, 7620, 7623, 7625, 7631)
    level_report(career, 7632)
    dialogues(career, 7651, 7682)
    level_report(career, 7683)


def test_middle_reports_tcp(tmp_path):
    """Resume an earned rank 61 and prove the ordinary contacts through level 75."""
    profile = load_profile()
    source = Path(os.environ["PWM_RANK_SIX_DB"]).resolve(strict=True)
    database = tmp_path / "middle-reports.sqlite3"
    with (
        closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src,
        closing(sqlite3.connect(database)) as dst,
    ):
        src.backup(dst)
    clock = Clock(datetime(2026, 12, 27, 16, tzinfo=timezone.utc).timestamp())
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
    ):
        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            assert career.role()["level"] == 59
            assert game.earned_cultivation_level(ROLE_ID) == 61
            complete_report_routes(career)
            ending = career.role(), career.holdings()
        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            assert (career.role(), career.holdings()) == ending
            assert all(career.stage(key) == missions.TURNED_IN for key in REPORTS)
