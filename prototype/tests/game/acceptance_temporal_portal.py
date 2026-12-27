"""Play the capital's temporal incursion through both personal copies over TCP."""

from dataclasses import replace
from functools import partial
from unittest.mock import patch

from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock, fields
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile

from pwm.db import missions, roles
from pwm.game.global_game import LEAVE_COPY_SCENE
from pwm.game.global_missions import (
    MISSION_OPERATE_NPC,
    MISSION_SPECIAL_OPERATE,
    MISSION_STATE_REQUEST,
)

PRELUDE, DISBELIEF, LETTER, REPORT = 2902, 2903, 4651, 4652
CAPITAL, INVASION, GATE = 6, 584, 585


def open_letter(career):
    """Report the previous assignment, open the letter and return to the general."""
    lead = career.game.missions[DISBELIEF]
    career.walk(lead.npc.area)
    career.accept(LETTER, False)
    career.accept(DISBELIEF)
    assert career.stage(DISBELIEF) == missions.COMPLETED
    career.commit(DISBELIEF, False)
    career.walk(lead.turn_in_npc.area)
    career.commit(DISBELIEF)
    assert career.stage(LETTER) == missions.ACCEPTED
    career.commit(LETTER, False)
    career.request(MISSION_STATE_REQUEST, (1, LETTER), (2, 0), (3, missions.COMPLETED))
    career.commit(LETTER)
    assert career.stage(REPORT) == missions.ACCEPTED
    career.request(MISSION_OPERATE_NPC, (1, REPORT), (3, 3), (4, 2005860))
    assert career.stage(REPORT) == missions.ACCEPTED
    career.finish_objective(career.game.missions[REPORT])
    career.commit(REPORT)
    assert career.stage(4653) is None


def enter(career, key, destination):
    """Use the verified departure and check ownership of the assigned room."""
    quest = career.game.missions[key]
    assert quest.arrival_scene == destination
    career.walk(quest.npc.area)
    career.accept(key)
    career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, key)), destination)
    assert career.scene().instance == career.role_id
    assert career.stage(key) == missions.TURNED_IN
    assert career.stage(key + 1) == missions.ACCEPTED


def hunt(career, key, count):
    """Defeat distinct quest actors and verify that the last kill does not pay."""
    quest = career.game.missions[key]
    if career.stage(key) is None:
        career.walk(quest.npc.area)
        career.accept(key)
    assert career.stage(key) == missions.ACCEPTED
    actors = [npc for npc in career.scene().npcs if npc.data_id == quest.loot.npc_data_id]
    assert len(actors) == count
    before = career.holdings()
    for i, actor in enumerate(actors):
        if i == count - 1:
            career.commit(key, False)
            assert career.stage(key) == missions.ACCEPTED
        target = career.game.combat_targets[quest.scene_class, actor.server_id]
        assert target.requires_mission == key
        career.victory(actor, actor.server_id, target.hp)
    assert career.holdings() == before
    assert career.stage(key) == missions.COMPLETED


def report_once(career, key):
    """Settle a completed objective at its actual local NPC and reject replay."""
    quest = career.game.missions[key]
    if quest.speak:
        career.finish_objective(quest)
    else:
        career.walk(quest.turn_in_npc.area)
    before = career.holdings()
    career.commit(key)
    career.commit(key, False)
    assert career.stage(key) == missions.TURNED_IN
    assert career.holdings() == (
        before[0] + quest.experience,
        before[1] + quest.silver,
        before[2] + quest.skill_soul,
    )


def seal_gate(career):
    """Reach the upper floor and close the portal after its full five seconds."""
    walk = career.game.missions[4658]
    career.commit(4658, False)
    career.walk(walk.action)
    assert career.stage(4658) == missions.COMPLETED
    career.commit(4658, False)
    report_once(career, 4658)
    hunt(career, 4659, 8)
    report_once(career, 4659)
    seal = career.game.missions[4660]
    career.walk(seal.npc.area)
    career.accept(4660)
    career.walk(seal.action, require_step=True)
    evidence = ((1, 4660), (2, 0), (3, missions.COMPLETED))
    before = career.holdings()
    career.request(MISSION_STATE_REQUEST, (1, 4660), (2, 0), (3, missions.ACCEPTED))
    for seconds in (0, 4):
        career.clock.value += seconds
        career.request(MISSION_STATE_REQUEST, *evidence)
        assert career.stage(4660) == missions.ACCEPTED
    career.clock.value += 1
    career.request(MISSION_STATE_REQUEST, *evidence)
    assert career.stage(4660) == missions.TURNED_IN
    assert career.holdings() == before
    assert career.stage(4661) == missions.ACCEPTED


def test_temporal_portal_rejoins_the_public_capital_after_both_battles(tmp_path):
    """Follow the story from a saved public prelude and resume both private copies.

    Args:
        tmp_path: Isolated campaign database directory.
    """
    clock = Clock(1_810_000_000.0)
    serve = partial(serve_profile, load_profile(), tmp_path / "portal.sqlite", ACCOUNTS, clock=clock)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
    ):
        with serve() as (web, game):
            city = game.scenes[CAPITAL]
            attributes = {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}
            game.create_role("second", "PortalWitness", attributes, [42, 131])
            role = game.create_role("first", "PortalVisit", attributes, [42, 131])["id"]
            with web.transaction(write=True) as db:
                roles.save_stats(db, role, level=79)
                assert missions.accept(db, role, PRELUDE, missions.TURNED_IN, None)
                assert roles.update_role_position(db, "first", role, city.spawn, city, city.ground_profile)
            connect = partial(selected, clock=clock, account="first", role=role)
            with connect(game) as career:
                open_letter(career)
                assert not fields(career.request(MISSION_SPECIAL_OPERATE, (1, 4657)), 10954)
                enter(career, 4653, INVASION)
                hunt(career, 4654, 12)
                career.commit(4654, False)
        with serve() as (_, game), connect(game) as career:
            assert (career.scene().class_id, career.scene().instance) == (INVASION, role)
            assert career.stage(4654) == missions.COMPLETED
            report_once(career, 4654)
            hunt(career, 4655, 6)
            report_once(career, 4655)
            career.acknowledge(career.request(LEAVE_COPY_SCENE), CAPITAL)
            assert career.stage(4656) == missions.ACCEPTED
            report_once(career, 4656)
            enter(career, 4657, GATE)
        with serve() as (_, game), connect(game) as career:
            assert (career.scene().class_id, career.scene().instance) == (GATE, role)
            seal_gate(career)
            career.acknowledge(career.request(LEAVE_COPY_SCENE), CAPITAL)
            report_once(career, 4661)
            career.accept(4662)
            report_once(career, 4662)
            paid = career.holdings()
        with serve() as (_, game), connect(game) as career:
            for key in range(4651, 4663):
                assert career.stage(key) == missions.TURNED_IN
                career.commit(key, False)
            assert career.holdings() == paid
            assert career.scene().class_id == CAPITAL


def test_outstanding_capital_reports_retain_the_saved_etherblade_contact(tmp_path):
    """Honor a pending report at the old contact without completing any new battles.

    Args:
        tmp_path: Isolated campaign database directory.
    """
    clock = Clock(1_810_000_000.0)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "pending.sqlite", ACCOUNTS, clock=clock) as (web, game),
    ):
        for index, (key, previous, skipped) in enumerate(((4656, 4594, 4655), (4661, 4656, 4660), (4662, 4643, 4661))):
            role = game.create_role("first", f"OldGuard{index}", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            city = game.scenes[11]
            quest = game.missions[key]
            with web.transaction(write=True) as db:
                roles.save_stats(db, role, level=79)
                assert missions.accept(db, role, previous, missions.TURNED_IN, None)
                assert missions.accept(db, role, key, missions.ACCEPTED, None)
                assert roles.update_role_position(db, "first", role, city.spawn, city, city.ground_profile)
            with selected(game, clock, "first", role) as career:
                before = career.holdings()
                career.commit(key, False)
                old_contact = quest.legacy_admission.turn_in_npc
                assert old_contact.data_id == (6387 if key == 4662 else 5657)
                career.finish_objective(replace(quest, turn_in_npc=old_contact))
                assert career.stage(key) == missions.COMPLETED
                career.commit(key)
                career.commit(key, False)
                assert career.stage(key) == missions.TURNED_IN
                assert career.stage(skipped) is None
                assert career.holdings() == (
                    before[0] + quest.experience,
                    before[1] + quest.silver,
                    before[2] + quest.skill_soul,
                )
