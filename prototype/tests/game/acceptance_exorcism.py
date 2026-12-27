"""Play the mounted exorcism route and two saved legacy reports over loopback TCP."""

import json
import os
from collections import Counter
from unittest.mock import patch

from acceptance_late_progression import Clock, fields, selected
from acceptance_middle_reports import travel
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from quest_profile_balance import path_resources
from test_global_game import ACCOUNTS, TEST_KEY

from pwm.db import missions
from pwm.game.global_game import LEAVE_COPY_SCENE
from pwm.game.global_inventory import load_bag
from pwm.game.global_missions import (
    MISSION_OPERATE_NPC,
    MISSION_SPECIAL_OPERATE,
    MISSION_STATE_REQUEST,
    MissionArea,
)

PRIOR, SAMPLING, PRODUCTION, APPLICATION, REPORT, CONTINUATION = range(2308, 2314)
LEGACY_PARENT = 2183
PUBLIC, PRIVATE = 34, 84


def checkpoint(game, name, prior):
    """Create an isolated role whose pre-scenario predecessor is already paid."""
    profile = game.scenes[11]
    role = game.create_role("local", name, {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
    game.save_position("local", role, tuple(profile.spawn), scene=profile)
    with game.world.transaction(write=True) as database:
        assert missions.accept(database, role, prior, missions.TURNED_IN, None)
    return role


def open_legacy_reports(old, database, clock):
    """Start one real old report and pay another before installing the new profile."""
    with serve_profile(old, database, ACCOUNTS, clock=clock) as (_, game):
        pending = checkpoint(game, "PendingDust", LEGACY_PARENT)
        paid = checkpoint(game, "PaidDust", LEGACY_PARENT)
        old_contact = game.missions[REPORT].turn_in_npc
        with selected(game, clock, pending, account="local", ticket=TEST_KEY) as career:
            career.walk(game.missions[REPORT].npc.area)
            career.accept(REPORT)
            career.walk(old_contact.area)
            assert career.stage(REPORT) == missions.ACCEPTED
            unpaid = career.holdings()
        with selected(game, clock, paid, account="local", ticket=TEST_KEY) as career:
            career.finish(REPORT)
            old_paid = career.holdings()
    return pending, unpaid, paid, old_paid


def check_legacy_reports(game, clock, pending, unpaid, paid, old_paid):
    """Complete a pending legacy report once and preserve an already paid report."""
    report = game.missions[REPORT]
    for role, before, state in ((pending, unpaid, missions.ACCEPTED), (paid, old_paid, missions.TURNED_IN)):
        with selected(game, clock, role, account="local", ticket=TEST_KEY) as career:
            assert career.stage(REPORT) == state
            assert career.holdings() == before
            old = report.legacy_admission.turn_in_npc
            career.walk(old.area)
            if state == missions.ACCEPTED:
                (actor,) = (
                    actor.server_id
                    for actor in career.scene().npcs
                    if actor.data_id == old.data_id and actor.position[::2] == old.area.position[::2]
                )
                career.request(MISSION_OPERATE_NPC, (1, REPORT), (3, 3), (4, actor))
                career.commit(REPORT)
            career.commit(REPORT, False)
            reward = tuple(now - then for now, then in zip(career.holdings(), before, strict=True))
            assert reward == (
                (report.experience, report.silver, report.skill_soul) if state == missions.ACCEPTED else (0, 0, 0)
            )
            assert career.stage(REPORT) == missions.TURNED_IN
            assert career.stage(PRODUCTION) is None
            print(json.dumps({"legacy_stage": state, "reward": reward}), flush=True)


def timed_action(career, mission_id, index, seconds=2):
    """Send the native completion-only report after the client-side delay."""
    career.clock.value += seconds
    return career.request(MISSION_STATE_REQUEST, (1, mission_id), (2, index), (3, missions.COMPLETED))


def inventory(career):
    """Read counts from the selected character's current backpack."""
    with career.game.world.transaction() as database:
        counts = Counter()
        for stack in load_bag(database, career.role_id).values():
            counts[stack.item_id] += stack.quantity
        return counts


def receipts(career, mission_id):
    """Read durable client-action receipts without changing mission stages."""
    with career.game.world.transaction() as database:
        return set(missions.pickup_receipts(database, career.role_id, mission_id))


def collect_two(career):
    """Finish the parent, travel to the collection map and establish two distinct receipts."""
    prior = career.game.missions[PRIOR]
    production = career.game.missions[PRODUCTION]
    report = career.game.missions[REPORT]
    career.walk(prior.npc.area)
    career.accept(PRIOR, False)
    career.walk(report.legacy_admission.turn_in_npc.area)
    career.accept(REPORT, False)
    with career.game.world.transaction(write=True) as database:
        assert missions.accept(database, career.role_id, prior.prerequisites[0], missions.TURNED_IN, None)
    career.finish(PRIOR)
    timed_action(career, SAMPLING, 0)
    assert not receipts(career, SAMPLING)
    travel(career, PUBLIC)
    for index in (0, 0, 1):
        obj = production.pickup_prerequisite.targets[index].objects[0]
        career.walk(obj.area, pickup=True)
        timed_action(career, SAMPLING, index)
    assert receipts(career, SAMPLING) == {502, 503}
    career.walk(production.npc.area)
    career.accept(PRODUCTION, False)


def make_dust(career):
    """Finish sampling, enter the personal workshop and commit a single recipe."""
    quest = career.game.missions[PRODUCTION]
    recipe = quest.copy_scene.production
    opening = inventory(career)
    quote = path_resources(
        [quest],
        career.role()["profession"],
        career.game.bag,
        snapshot={"items": opening, "silver": career.holdings()[1]},
        include_ledger=True,
    )
    assert quote["first_unfunded_operation"] is None
    (step,) = quote["ledger"]
    (pickup,) = step["pickup_before_acceptance"]
    assert pickup["mission_id"] == SAMPLING
    assert receipts(career, SAMPLING) == {502, 503}
    last = quest.pickup_prerequisite.targets[2].objects[0]
    career.walk(last.area, pickup=True)
    timed_action(career, SAMPLING, 2)
    timed_action(career, SAMPLING, 2)
    assert receipts(career, SAMPLING) == {502, 503, 504}
    assert inventory(career) - opening == Counter(pickup["grants"]) == Counter({recipe.material: 1})
    career.walk(quest.npc.area)
    career.accept(PRODUCTION)
    career.request(MISSION_STATE_REQUEST, (1, PRODUCTION), (2, 0), (3, missions.COMPLETED))
    assert career.stage(PRODUCTION) == missions.ACCEPTED
    assert inventory(career) - opening == Counter({recipe.material: 1})
    entry = career.request(MISSION_SPECIAL_OPERATE, (1, PRODUCTION))
    assert fields(entry, 10954)[0][2] == career.role_id
    career.acknowledge(entry, PRIVATE)
    career.acknowledge(career.request(LEAVE_COPY_SCENE), PUBLIC)
    assert career.stage(PRODUCTION) == missions.ACCEPTED
    career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, PRODUCTION)), PRIVATE)
    event = quest.copy_scene.events[0]
    career.walk(MissionArea(event.interaction.position, event.interaction.radius))
    made = career.request(MISSION_STATE_REQUEST, (1, PRODUCTION), (2, 0), (3, missions.COMPLETED))
    career.acknowledge(made, PUBLIC)
    assert career.stage(PRODUCTION) == missions.COMPLETED
    assert inventory(career) - opening == Counter(quote["items"]) == Counter({recipe.product: 1})
    print(
        json.dumps(
            {
                "collection_receipts": sorted(receipts(career, SAMPLING)),
                "private_instance": career.role_id,
                "quoted_pickup": pickup,
                "native_output": dict(inventory(career) - opening),
            }
        ),
        flush=True,
    )


def report_dust(career):
    """Resume the paid-only application, consume the product and earn the report once."""
    quest = career.game.missions[PRODUCTION]
    product = quest.copy_scene.production.product
    assert career.stage(PRODUCTION) == missions.COMPLETED
    assert inventory(career)[product] == 1
    career.request(MISSION_STATE_REQUEST, (1, PRODUCTION), (2, 0), (3, missions.COMPLETED))
    timed_action(career, APPLICATION, 0)
    assert not receipts(career, APPLICATION)
    before = career.holdings()
    career.commit(PRODUCTION)
    career.commit(PRODUCTION, False)
    assert career.stage(PRODUCTION) == missions.TURNED_IN
    assert tuple(after - previous for previous, after in zip(before, career.holdings(), strict=True)) == (
        quest.experience,
        quest.silver,
        quest.skill_soul,
    )
    report = career.game.missions[REPORT]
    held = inventory(career)
    quote = path_resources(
        [report],
        career.role()["profession"],
        career.game.bag,
        snapshot={"items": held, "silver": career.holdings()[1]},
        include_ledger=True,
    )
    assert quote["first_unfunded_operation"] is None
    (application,) = quote["ledger"][0]["pickup_before_acceptance"]
    assert application["mission_id"] == APPLICATION
    timed_action(career, APPLICATION, 0)
    assert inventory(career)[product] == 1
    assert career.stage(REPORT) is None
    target = career.game.missions[REPORT].pickup_prerequisite.targets[0].objects[0]
    career.walk(target.area, pickup=True)
    timed_action(career, APPLICATION, 0, seconds=1)
    assert not receipts(career, APPLICATION)
    assert inventory(career)[product] == 1
    timed_action(career, APPLICATION, 0)
    timed_action(career, APPLICATION, 0)
    assert receipts(career, APPLICATION) == {508}
    assert held - inventory(career) == Counter(application["costs"]) == Counter({product: 1})
    assert career.stage(REPORT) == missions.ACCEPTED
    career.finish(REPORT)


def test_mounted_exorcism_route_tcp(tmp_path, monkeypatch):
    """Replay the new route and old reports through actual protocol entry points."""
    new = load_profile()
    monkeypatch.setenv("PWM_ACCEPTANCE_PROFILE", os.environ["PWM_EXORCISM_LEGACY_PROFILE"])
    old = load_profile()
    database = tmp_path / "exorcism.sqlite3"
    clock = Clock(1_810_000_000.0)
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
    ):
        legacy = open_legacy_reports(old, database, clock)
        with serve_profile(new, database, ACCOUNTS, clock=clock) as (_, game):
            check_legacy_reports(game, clock, *legacy)
            assert len(game.scenes) == len(old[3]["extra_scenes"]) + 2
            role = checkpoint(game, "ExorcismRunner", LEGACY_PARENT)
            with selected(game, clock, role, account="local", ticket=TEST_KEY) as career:
                collect_two(career)
        with serve_profile(new, database, ACCOUNTS, clock=clock) as (_, game):
            with selected(game, clock, role, account="local", ticket=TEST_KEY) as career:
                make_dust(career)
        with serve_profile(new, database, ACCOUNTS, clock=clock) as (_, game):
            with selected(game, clock, role, account="local", ticket=TEST_KEY) as career:
                report_dust(career)
                assert [career.stage(key) for key in (PRIOR, PRODUCTION, REPORT)] == [missions.TURNED_IN] * 3
                assert not {SAMPLING, APPLICATION} & game.missions.keys()
                assert career.stage(CONTINUATION) is None
                assert game.missions[CONTINUATION].prerequisites == (REPORT,)
                print(json.dumps({"turned_in": [PRIOR, PRODUCTION, REPORT], "application_receipts": [508]}), flush=True)


def test_mounted_exorcism_receipt_costs_tcp(tmp_path):
    """Match the pickup, recipe and application estimates to one current-profile role."""
    clock = Clock(1_810_000_000.0)
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
        serve_profile(load_profile(), tmp_path / "exorcism-costs.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        role = checkpoint(game, "DustCostTester", LEGACY_PARENT)
        with selected(game, clock, role, account="local", ticket=TEST_KEY) as career:
            collect_two(career)
            make_dust(career)
            report_dust(career)
