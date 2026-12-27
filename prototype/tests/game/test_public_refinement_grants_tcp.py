"""Exercise the starter refinement grants and lessons on the mounted world."""

import json
import os
from math import dist
from unittest.mock import patch

import pytest
from acceptance_exorcism import inventory, timed_action
from acceptance_growth_quests import pay, role_at
from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock, fields
from acceptance_late_progression import selected as select_local
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from acceptance_rank_ladder import private_fight
from acceptance_ring_refinement import STONE, supplies
from test_global_game import ACCOUNTS as RANK_ACCOUNTS
from test_mission_movement_route import prepare_source

from pwm.db import missions, refinement
from pwm.game.global_game import ENTER_SCENE
from pwm.game.global_inventory import BACKPACK
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE, MissionArea
from pwm.game.lab_refinement import REFINE_EQUIPMENT, REFINE_RESULT


@pytest.fixture(scope="module")
def refinement_world():
    """Mount the selected profile once for the independent lessons."""
    paths = os.environ.get("PWM_PUBLIC_REFINEMENT_PROFILE")
    if paths is None:
        pytest.skip("composed public refinement profile was not selected")
    with pytest.MonkeyPatch.context() as settings, cache_route_searches():
        settings.setenv("PWM_ACCEPTANCE_PROFILE", paths)
        yield load_profile()


def play_grant_battle(career, quest):
    """Defeat each checked personal target for the starter equipment grant."""
    scene = career.scene()
    owners = career.game.open_defeat_actors[scene.class_id]
    targets = [actor for actor in scene.npcs if owners.get(actor.server_id) == quest.mission_id]
    assert len(targets) == quest.loot.count
    for actor in targets:
        health = career.game.combat_targets[scene.class_id, actor.server_id].hp
        career.victory(actor, actor.server_id, health)


def play_grant_visit(career, quest):
    """Enter the issued personal room and complete its observed waypoint."""
    public = career.scene().class_id
    visit = quest.copy_scene
    entry = career.request(MISSION_SPECIAL_OPERATE, (1, quest.mission_id))
    assert fields(entry, ENTER_SCENE)[0][2] == career.role_id
    career.acknowledge(entry, visit.scene_class)
    (event,) = visit.events
    assert not fields(timed_action(career, quest.mission_id, 0, seconds=0), ENTER_SCENE)
    assert career.stage(quest.mission_id) == missions.ACCEPTED
    career.walk(event.interaction)
    career.acknowledge(timed_action(career, quest.mission_id, 0, seconds=0), public)


def win_starter_gear(career, quest):
    """Earn and pay a grant only after its configured battle or observation."""
    key = quest.mission_id
    career.walk(quest.npc.area)
    career.accept(key)
    career.commit(key, False)
    if quest.loot:
        play_grant_battle(career, quest)
    elif quest.copy_scene:
        play_grant_visit(career, quest)
    else:
        career.walk(quest.action)
        timed_action(career, key, 0, seconds=quest.interaction_seconds or 0)
    career.walk(quest.turn_in_npc.area)
    pay(career, key)


def refine_issued_weapon(career, lesson, weapon, stone):
    """Perform the first native upgrade with the issued GUID at the actual mentor."""
    scene = career.scene()
    mentor = min(
        (actor for actor in scene.npcs if actor.data_id == lesson.npc.data_id),
        key=lambda actor: dist(actor.position, lesson.npc.area.position),
    )
    request = ((1, BACKPACK), (2, weapon.guid), (3, stone.guid), (7, mentor.server_id))
    radius = career.game.bag.refinement.npc_radius
    current = career.role()
    if dist(tuple(current[axis] for axis in "xyz"), mentor.position) > radius:
        assert not fields(career.request(REFINE_EQUIPMENT, *request), REFINE_RESULT)
        assert career.stage(lesson.mission_id) == missions.ACCEPTED
        assert inventory(career)[STONE] == 1
    career.walk(MissionArea(mentor.position, min(0.6, radius)))
    result = fields(career.request(REFINE_EQUIPMENT, *request), REFINE_RESULT)
    assert result == [{1: 1, 2: 1}], (lesson.mission_id, mentor.data_id, result)
    assert not fields(career.request(REFINE_EQUIPMENT, *request), REFINE_RESULT)
    with career.game.world.transaction() as connection:
        assert refinement.refinement_levels(connection, career.role_id, weapon.item_id) == {weapon.guid: 1}
    assert inventory(career)[STONE] == 0
    return mentor.data_id


@pytest.mark.parametrize(
    ("grant_id", "lesson_id", "prior"),
    ((454, 1960, (453,)), (401, 1961, (462,)), (475, 1962, ()), (596, 1963, (595,))),
)
def test_mounted_public_refinement_grant(tmp_path, refinement_world, grant_id, lesson_id, prior):
    """Earn the gear and stone, refine once and collect a single lesson reward."""
    clock = Clock(2_000_000_000)
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(refinement_world, tmp_path / "lesson.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        grant, lesson = game.missions[grant_id], game.missions[lesson_id]
        role = role_at(game, f"Refine{lesson_id}", grant.scene_class, 4, previous=prior)
        with selected(game, clock, "first", role) as career:
            weapon_id = grant.profession_items[str(career.role()["profession"])]
            assert lesson.refine_gear.grant_mission_id == grant_id
            assert career.stage(grant_id) is None and career.stage(lesson_id) is None
            assert inventory(career)[weapon_id] == inventory(career)[STONE] == 0
            win_starter_gear(career, grant)
            assert career.stage(lesson_id) == missions.ACCEPTED
            with game.world.transaction() as connection:
                issued = missions.issued_item(connection, role, grant_id)
                assert not refinement.refinement_levels(connection, role, weapon_id)
            (weapon,) = (stack for stack in supplies(career) if stack.item_id == weapon_id)
            (stone,) = (stack for stack in supplies(career) if stack.item_id == STONE)
            assert weapon.guid == issued and weapon.bound and weapon.quantity == stone.quantity == 1
            career.walk(lesson.turn_in_npc.area)
            career.commit(lesson_id, False)
            mentor = refine_issued_weapon(career, lesson, weapon, stone)
            career.walk(lesson.turn_in_npc.area)
            opening = career.holdings()
            pay(career, lesson_id)
            assert tuple(after - before for before, after in zip(opening, career.holdings(), strict=True)) == (
                lesson.experience,
                lesson.silver,
                lesson.skill_soul,
            )
            authority = [
                candidate.mission_id
                for candidate in game.refinement_missions
                if candidate.scene_class == lesson.scene_class
                and candidate.npc
                and candidate.npc == candidate.turn_in_npc
                and candidate.npc.data_id == mentor
            ]
            print(
                json.dumps(
                    {
                        "grant": grant_id,
                        "lesson": lesson_id,
                        "gear": weapon.item_id,
                        "guid": weapon.guid,
                        "mentor": mentor,
                        "scene": lesson.scene_class,
                        "configured_workshop": game.bag.refinement.npc_data_id,
                        "mentor_lessons": authority,
                    }
                ),
                flush=True,
            )


@pytest.mark.parametrize(("grant_id", "lesson_id", "profession"), ((358, 1957, 0), (377, 1958, 2), (338, 1959, 4)))
def test_mounted_rank_refinement_resumes_before_and_after_debit(
    tmp_path, refinement_world, grant_id, lesson_id, profession
):
    """Earn the rank kit, resume the unspent grant and recover the unpaid refinement."""
    database = tmp_path / "rank-refinement.sqlite3"
    clock = Clock(2_000_000_000)
    account = "local"
    with patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)):
        with serve_profile(refinement_world, database, RANK_ACCOUNTS, clock=clock) as (world, game):
            grant, lesson = game.missions[grant_id], game.missions[lesson_id]
            weapon_id = grant.profession_items[str(profession)]
            assert lesson.refine_gear.grant_mission_id == grant_id
            role = game.create_role(
                account, f"RankRefine{lesson_id}", {2: 0, 3: profession, 4: 17, 5: 23, 6: 31}, [42, 131]
            )["id"]
            prepare_source(game, world, role, grant, 4)
            with select_local(game, clock, role, account=account) as career:
                assert career.stage(grant_id) is None and career.stage(lesson_id) is None
                assert inventory(career)[weapon_id] == inventory(career)[STONE] == 0
                private_fight(career, grant_id)
                assert career.stage(lesson_id) == missions.ACCEPTED
                with world.transaction() as connection:
                    grant_guid = missions.issued_item(connection, role, grant_id)
                    assert not refinement.refinement_levels(connection, role, weapon_id)
                (weapon,) = (stack for stack in supplies(career) if stack.item_id == weapon_id)
                (stone,) = (stack for stack in supplies(career) if stack.item_id == STONE)
                assert weapon.bound and weapon.guid == grant_guid and weapon.quantity == stone.quantity == 1

        with (
            serve_profile(refinement_world, database, RANK_ACCOUNTS, clock=clock) as (world, game),
            select_local(game, clock, role, account=account) as career,
        ):
            lesson = game.missions[lesson_id]
            assert career.stage(grant_id) == missions.TURNED_IN
            assert career.stage(lesson_id) == missions.ACCEPTED
            assert weapon in supplies(career) and stone in supplies(career)
            career.walk(lesson.turn_in_npc.area)
            career.commit(lesson_id, False)
            mentor = refine_issued_weapon(career, lesson, weapon, stone)
            assert career.stage(lesson_id) == missions.COMPLETED
            unpaid = career.holdings()

        with (
            serve_profile(refinement_world, database, RANK_ACCOUNTS, clock=clock) as (world, game),
            select_local(game, clock, role, account=account) as career,
        ):
            lesson, grant = game.missions[lesson_id], game.missions[grant_id]
            assert career.stage(lesson_id) == missions.COMPLETED
            assert career.holdings() == unpaid
            with world.transaction() as connection:
                assert missions.issued_item(connection, role, grant_id) == weapon.guid
                assert refinement.refinement_levels(connection, role, weapon_id) == {weapon.guid: 1}
            assert weapon in supplies(career) and inventory(career)[STONE] == 0
            career.walk(lesson.turn_in_npc.area)
            pay(career, lesson_id)
            career.walk(grant.npc.area)
            career.commit(grant_id, False)
            assert not fields(career.request(MISSION_SPECIAL_OPERATE, (1, grant_id)), ENTER_SCENE)
            paid = tuple(after - before for before, after in zip(unpaid, career.holdings(), strict=True))
            assert paid == (lesson.experience, lesson.silver, lesson.skill_soul)
            assert inventory(career)[weapon_id] == 1 and inventory(career)[STONE] == 0
            print(
                json.dumps(
                    {
                        "grant": grant_id,
                        "lesson": lesson_id,
                        "gear": weapon_id,
                        "guid": weapon.guid,
                        "mentor": mentor,
                        "stone": STONE,
                        "debited": 1,
                        "resumed": ["accepted", "completed"],
                        "award": paid,
                    }
                ),
                flush=True,
            )
