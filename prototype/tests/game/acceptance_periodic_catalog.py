"""Exercise the periodic contracts of a composed quest world.

Set PWM_ACCEPTANCE_PROFILE to the maps, combat and support layers in launch
order. Run this module explicitly with pytest to exercise the mounted catalog.
"""

from collections import Counter
from datetime import datetime, time, timedelta, timezone
from unittest.mock import patch

import pytest
from acceptance_late_progression import ACCOUNT, ACCOUNTS, Clock, selected
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from sqlalchemy import select

from pwm.config.mission_trade_cycle import entry_offer
from pwm.db import mission_periods, missions, roles
from pwm.db.query import execute
from pwm.db.wallet import wallet_balance
from pwm.game import global_treasure
from pwm.game.global_missions import MissionArea
from pwm.game.global_shop import SILVER_COIN
from pwm.game.global_world_time import DAY_SECONDS, calendar, day_offset, next_world_reset, world_day

TIMER_IDS = {
    2921,
    2928,
    *range(3100, 3107),
    5108,
    5124,
    *range(5549, 5555),
    5663,
    5673,
    *range(7939, 7945),
}
INTRO = {160}
ANNIVERSARY = set(range(171, 183))
WINTER = {7737, 7739, 7745, 7751, 7756, 7757, 7758, 7792, 7793}
ATTRIBUTES = {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}


@pytest.fixture(scope="module")
def world():
    """Load the selected complete world without inheriting operator accounts."""
    return load_profile()


def create_role(game, account, name, *, profession=4):
    """Create a terminal-level character for stable experience deltas.

    Args:
        game: Mounted game with an active role catalog.
        account: Owner of the new role.
        name: Unique local role name.
        profession: Profession required by the quest under test.

    Returns:
        Saved role ID.
    """
    sex = next(sex for sex in (0, 1) if game.creation_models is None or (profession, sex) in game.creation_models)
    role = game.create_role(account, name, ATTRIBUTES | {2: sex, 3: profession}, [42, 131])["id"]
    with game.world.transaction(write=True) as db:
        roles.save_stats(db, role, level=game.level_limits.max_auto_level)
    return role


def seed_parents(db, role, quest):
    """Supply prerequisite receipts to start the proof at the selected objective.

    Args:
        db: Write transaction for the fixture.
        role: Character receiving the prerequisite receipts.
        quest: Native mission under test.
    """
    access = quest.access
    keys = set(quest.prerequisites)
    if access:
        keys.update(access.all_of)
        keys.update(access.any_of[:1])
    for key in sorted(keys):
        if missions.mission_stage(db, role, key) is None:
            assert missions.accept(db, role, key, missions.TURNED_IN, None)


def receipt_history(db, role, mission):
    """Read the paid and open days from the native daily attempt table.

    Args:
        db: Transaction reading the restored state.
        role: Character owning the attempts.
        mission: Exact mission ID.

    Returns:
        Acceptance and payout day pairs in chronological order.
    """
    rows = missions.DailyAttempt
    return list(
        execute(
            db,
            select(rows.accepted_day, rows.paid_day)
            .where(rows.character_id == role, rows.mission_id == mission)
            .order_by(rows.accepted_day),
        )
    )


def objective_completed(db, role, quest):
    """Stage the completion that a mission objective supplies to the period logic.

    Args:
        db: Write transaction for the fixture.
        role: Character with an active mission.
        quest: Native mission under test.
    """
    if not quest.complete_on_accept:
        assert quest.advance(db, role, missions.ACCEPTED, missions.COMPLETED)
    assert missions.mission_stage(db, role, quest.mission_id) == missions.COMPLETED


def settle_after_objective(web, role, quest, day, *, allowed):
    """Use ordinary settlement to verify one receipt and rollback on refusal.

    Args:
        web: Test world owning the transaction.
        role: Character requesting a payout.
        quest: Native mission finishing its active attempt.
        day: Settlement day in the world's calendar.
        allowed: Whether the settlement is expected to succeed.
    """
    key = quest.mission_id
    with web.transaction(write=True) as db:
        changed = quest.advance(db, role, missions.COMPLETED, missions.TURNED_IN)
        settled = changed and missions.settle_daily_attempt(db, role, key, day)
        if changed and not settled:
            db.rollback()
        assert bool(settled) is allowed, (key, day)
    with web.transaction() as db:
        expected = missions.TURNED_IN if allowed or not changed else missions.COMPLETED
        assert missions.mission_stage(db, role, key) == expected, (key, day)


def test_every_daily_assignment_preserves_and_reopens_only_its_current_attempt(world, tmp_path):
    """Apply the shared period contract to every effective daily quest, including legacy saves."""
    with serve_profile(world, tmp_path / "daily-periods.sqlite3", ACCOUNTS) as (web, game):
        role = create_role(game, ACCOUNT, "DailyPeriods")
        legacy = create_role(game, ACCOUNT, "LegacyPeriods")
        quests = [quest for quest in game.missions.values() if quest.repeat_daily]
        assert len(quests) == 140
        with calendar(web.settings.game):
            for quest in quests:
                key = quest.mission_id
                begin = next_world_reset(quest.offer_window.starts_at if quest.offer_window else 2_000_000_000) - 1
                first = world_day(begin)
                second = first + 1
                third = second + 1
                with web.transaction(write=True) as db:
                    for current in (role, legacy):
                        seed_parents(db, current, quest)
                    assert missions.can_start_daily(db, role, key, first)
                    assert quest.accept(db, role, now=begin), key
                    assert not quest.accept(db, role, now=begin), key
                    assert not quest.accept(db, role, now=begin + 1), key
                    assert receipt_history(db, role, key) == [(first, None)], key
                    objective_completed(db, role, quest)
                settle_after_objective(web, role, quest, first - 1, allowed=False)
                settle_after_objective(web, role, quest, second, allowed=True)
                settle_after_objective(web, role, quest, second, allowed=False)
                with web.transaction(write=True) as db:
                    assert receipt_history(db, role, key) == [(first, second)], key
                    assert not missions.can_start_daily(db, role, key, second)
                    assert not quest.accept(db, role, now=begin + 1), key
                    assert missions.can_start_daily(db, role, key, third)
                    assert quest.accept(db, role, now=begin + DAY_SECONDS + 1), key
                    assert receipt_history(db, role, key) == [(first, second), (third, None)], key
                    assert not missions.settle_daily_attempt(db, role, key, second), key
                    if not quest.complete_on_accept:
                        assert missions.mission_stage(db, role, key) == missions.ACCEPTED
                        assert missions.active_objective_count(db, role, key) == 0
                        assert not quest.advance(db, role, missions.COMPLETED, missions.TURNED_IN)
                    objective_completed(db, role, quest)
                    assert missions.accept(db, legacy, key, missions.TURNED_IN, None)
                    assert not missions.can_start_daily(db, legacy, key, first, date_legacy=True), key
                    assert not quest.accept(db, legacy, now=begin), key
                    assert receipt_history(db, legacy, key) == [(first, first)], key
                    assert quest.accept(db, legacy, now=begin + 1), key
                    assert receipt_history(db, legacy, key) == [(first, first), (second, None)], key
                settle_after_objective(web, role, quest, third, allowed=True)
                settle_after_objective(web, role, quest, third, allowed=False)
            print(f"daily_periods={sorted(q.mission_id for q in quests)}", flush=True)


def test_every_seasonal_offer_has_exact_open_and_close_edges(world, tmp_path):
    """Check all three actual windows on a fresh role and preserve accepted progress."""
    with serve_profile(world, tmp_path / "seasonal-windows.sqlite3", ACCOUNTS) as (web, game):
        role = create_role(game, ACCOUNT, "SeasonalOffers")
        quests = [quest for quest in game.missions.values() if quest.offer_window]
        assert {q.mission_id for q in quests} == INTRO | ANNIVERSARY | WINTER
        assert sorted(Counter((q.offer_window.starts_at, q.offer_window.ends_at) for q in quests).values()) == [
            1,
            9,
            12,
        ]
        with calendar(web.settings.game):
            for quest in quests:
                key = quest.mission_id
                offer = quest.offer_window
                context = {"scene_delivery": quest.deliver_on_arrival}
                assert quest.repeat_daily == (key not in INTRO), key
                with web.transaction(write=True) as db:
                    seed_parents(db, role, quest)
                    assert not quest.accept(db, role, now=offer.starts_at - 1, **context), key
                    assert not quest.accept(db, role, now=offer.ends_at, **context), key
                    assert not quest.accept(db, role, now=offer.ends_at + DAY_SECONDS, **context), key
                    assert missions.mission_stage(db, role, key) is None, key
                    assert not receipt_history(db, role, key), key
                    assert quest.accept(db, role, now=offer.starts_at, **context), key
                    assert not quest.accept(db, role, now=offer.ends_at, **context), key
                    objective_completed(db, role, quest)
                closing_day = world_day(offer.ends_at)
                if quest.repeat_daily:
                    settle_after_objective(web, role, quest, closing_day, allowed=True)
                else:
                    with web.transaction(write=True) as db:
                        assert quest.advance(db, role, missions.COMPLETED, missions.TURNED_IN), key
                with web.transaction(write=True) as db:
                    assert not quest.accept(db, role, now=offer.ends_at + DAY_SECONDS, **context), key
                    assert missions.mission_stage(db, role, key) == missions.TURNED_IN
        print(f"seasonal_offers={sorted(q.mission_id for q in quests)}", flush=True)


def balances(game, account, role):
    """Read the committed XP, silver and spirit without requesting a payout."""
    row = game.role(account, role)
    with game.world.transaction() as db:
        silver = wallet_balance(db, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN])
    return row["experience"], silver, row["skill_soul"] or 0


def test_all_25_waits_recover_the_correct_saved_deadline_and_pay_once(world, tmp_path):
    """Reconcile the 24 world resets and the distinct 5124 timer after startup."""
    accounts = {f"role{key}": f"local-deadline-fixture-{key:016d}" for key in sorted(TIMER_IDS)}
    database = tmp_path / "daily-waits.sqlite3"
    clock = Clock(2_000_000_000)
    subjects = {}
    with serve_profile(world, database, accounts, clock=clock) as (web, game), calendar(web.settings.game):
        boundary = next_world_reset(clock.value)
        clock.value = boundary - 1
        assert set(q.mission_id for q in game.missions.values() if q.wait_for_world_reset) | {5124} == TIMER_IDS
        for key in sorted(TIMER_IDS):
            quest = game.missions[key]
            account = f"role{key}"
            profession = quest.access.professions[0] if quest.access and quest.access.professions else 4
            role = create_role(game, account, f"Timer{key}", profession=profession)
            expected = boundary if key != 5124 else clock.value + 86_399
            subjects[key] = account, role, expected
            contact = quest.turn_in_npc
            scene = game.scenes[contact.scene_class]
            with web.transaction(write=True) as db:
                seed_parents(db, role, quest)
                assert roles.update_role_position(db, account, role, contact.area.position, scene, scene.ground_profile)
                for pickup in quest.pickup_steps:
                    for index, target in enumerate(pickup.targets):
                        for obj in target.objects[: target.count]:
                            assert missions.record_pickup_receipt(
                                db, role, pickup.pickup_mission_id, obj.object_id, pickup.definition(index, obj)
                            )
                assert quest.accept(db, role, now=clock.value), key
                assert not quest.accept(db, role, now=clock.value), key
                done, active = missions.mission_timers(db, role, clock.value, mission_ids=TIMER_IDS)
                assert done == () and active == [(key, expected)], key
            assert game.change_mission(account, role, quest, commit=True, contact_scene=scene) is None, key

    with serve_profile(world, database, accounts, clock=clock) as (web, game), calendar(web.settings.game):
        for key, (account, role, expected) in subjects.items():
            quest = game.missions[key]
            scene = game.scenes[quest.turn_in_npc.scene_class]
            clock.value = expected - 1
            before = balances(game, account, role)
            with web.transaction(write=True) as db:
                done, active = missions.mission_timers(db, role, clock.value, mission_ids=TIMER_IDS)
                assert done == () and active == [(key, expected)], key
            assert game.change_mission(account, role, quest, commit=True, contact_scene=scene) is None, key
            assert balances(game, account, role) == before, key
            clock.value = expected
            with web.transaction(write=True) as db:
                assert missions.mission_timers(db, role, clock.value, mission_ids=TIMER_IDS) == ((key,), []), key
                assert missions.mission_timers(db, role, clock.value, mission_ids=TIMER_IDS) == ((), []), key
            assert game.change_mission(account, role, quest, commit=True, contact_scene=scene) is not None, key
            expected_delta = quest.experience, quest.silver, quest.skill_soul
            paid = balances(game, account, role)
            assert tuple(finish - start for finish, start in zip(paid, before, strict=True)) == expected_delta, key
            assert game.change_mission(account, role, quest, commit=True, contact_scene=scene) is None, key
            assert balances(game, account, role) == paid, key
        print(f"world_reset_ids={sorted(TIMER_IDS - {5124})} personal_countdown=5124", flush=True)


def current_attempt(game, role):
    """Read the actual office's immutable receipt and ordered step journal."""
    with game.world.transaction() as db:
        return mission_periods.latest(db, role, game.trade_office.cycle.statistics_id)


def all_settlements(game, role):
    """Load every paid step and token across all attempts by this character."""
    step = mission_periods.CompletedStep
    condition = (step.role_id == role) & (step.family_id == game.trade_office.cycle.statistics_id)
    with game.world.transaction() as db:
        return {
            (row[0], row[1]): row[2]
            for row in execute(
                db,
                select(step.start_day, step.mission_id, step.token_guid).where(condition),
            )
        }


def start_ready(career, variant):
    """Walk to the mounted merchant before submitting trade acceptance."""
    giver = variant.steps[0].giver
    career.walk(MissionArea(tuple(giver.position), giver.radius))


def test_mounted_trade_rotation_receipts_periods_and_stale_tokens(world, tmp_path):
    """Exercise all 40 mounted steps and retry a stale first-rotation token."""
    profile = world
    settings, _, _, options = profile
    cycle = options["mission_trade"]
    assert cycle.policy.calendar == "world_day"
    assert cycle.activity.minimum_level > 1
    assert {row.root_mission_id for row in cycle.variants} == {7001, 7101, 7201, 7301}
    expected = {step.mission_id for variant in cycle.variants for step in variant.steps}
    assert len(expected) == 40
    date = cycle.policy.epoch_utc
    with calendar(settings.model.game):
        base = datetime.combine(date, time(), tzinfo=timezone.utc).timestamp() + day_offset()
    clock = Clock(base)
    db_path = tmp_path / "mounted-trade.sqlite3"

    def game_clock():
        """Advance the movement clock with the synthetic server clock."""
        return int(clock.value * 1_000_000_000)

    first = cycle.variants[0]
    source = first.steps[0].giver.scene_id
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=game_clock),
        serve_profile(profile, db_path, ACCOUNTS, clock=clock) as (web, game),
    ):
        assert game.trade_office.cycle == cycle
        assert set(game.trade_office.steps) == expected
        assert not expected.intersection(game.missions)
        scene = game.scenes[source]
        role = game.create_role(ACCOUNT, "PaperclipAudit", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        minimum = cycle.activity.minimum_level
        with web.transaction(write=True) as db:
            roles.save_stats(db, role, level=minimum - 1)
            assert roles.update_role_position(db, ACCOUNT, role, scene.spawn, scene, scene.ground_profile)
        with selected(game, clock, role) as career:
            start_ready(career, first)
            career.paperclip(False)
            with web.transaction(write=True) as db:
                roles.save_stats(db, role, level=minimum)
            start_wealth = career.holdings()
            for offset, variant in enumerate(cycle.variants):
                clock.value = base + offset * DAY_SECONDS
                start_ready(career, variant)
                office = game.trade_office
                now, game_day = office._calendar_time()
                assert game_day == date + timedelta(days=offset)
                other_roots = [candidate.root_mission_id for candidate in cycle.variants if candidate != variant]
                for wrong in other_roots:
                    career.accept(wrong, False)
                before = current_attempt(game, role)
                assert (
                    entry_offer(cycle, role, career.role()["level"], now, before, day=game_day).kind
                    == "start_candidate"
                )
                career.paperclip()
                settled = current_attempt(game, role)
                assert (settled.start_day, settled.root_mission_id, settled.next_mission_id, settled.token_guid) == (
                    game_day,
                    variant.root_mission_id,
                    None,
                    None,
                )
                start_ready(career, variant)
                clock.value = base + (offset + 1) * DAY_SECONDS - 1
                career.accept(variant.root_mission_id, False)
                for wrong in other_roots:
                    career.accept(wrong, False)
                assert current_attempt(game, role) == settled
            ledger = all_settlements(game, role)
            expected_ledger = {
                ((date + timedelta(days=index)).isoformat(), step.mission_id)
                for index, variant in enumerate(cycle.variants)
                for step in variant.steps
            }
            assert set(ledger) == expected_ledger and len(set(ledger.values())) == 40
            totals = tuple(after - previous for previous, after in zip(start_wealth, career.holdings(), strict=True))
            assert totals == (
                sum(v.total_experience for v in cycle.variants),
                sum(v.total_silver for v in cycle.variants),
                0,
            )
            print(f"mounted_trade_ids={sorted(expected)} receipts={len(ledger)} totals={totals}", flush=True)

            clock.value = base + 4 * DAY_SECONDS
            start_ready(career, first)
            career.accept(first.root_mission_id)
            active = current_attempt(game, role)
            assert active.start_day == date + timedelta(days=4) and active.next_mission_id == first.root_mission_id
            assert active.token_guid != ledger[date.isoformat(), first.root_mission_id]
            career.accept(first.root_mission_id, False)

    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=game_clock),
        serve_profile(profile, db_path, ACCOUNTS, clock=clock) as (_, game),
        selected(game, clock, role) as career,
    ):
        assert all_settlements(game, role) == ledger
        clock.value = base + 5 * DAY_SECONDS
        assert current_attempt(game, role) == active
        step = first.steps[0]
        giver = cycle.variants[1].steps[0].giver
        career.walk(MissionArea(tuple(giver.position), giver.radius))
        career.accept(cycle.variants[1].root_mission_id, False)
        recipient = step.recipient
        career.walk(MissionArea(tuple(recipient.position), recipient.radius))
        actor = game.trade_office.merchants[recipient.scene_id, recipient.npc_id]
        old_token = ledger[date.isoformat(), step.mission_id]
        before = career.holdings()
        assert not game.trade_office.report(ACCOUNT, role, step.mission_id, actor, old_token)
        assert current_attempt(game, role) == active and career.holdings() == before
        career.commit(step.mission_id)
        career.commit(step.mission_id, False)
        updated = all_settlements(game, role)
        assert updated == ledger | {(active.start_day.isoformat(), step.mission_id): active.token_guid}
        assert tuple(a - b for a, b in zip(career.holdings(), before, strict=True)) == (step.experience, step.silver, 0)


def test_all_mounted_treasure_variants_share_one_daily_admission_and_payment(world, tmp_path):
    """Use the production dig admission for all twenty configured hunt variants."""
    with serve_profile(world, tmp_path / "treasure-quota.sqlite3", ACCOUNTS) as (web, game):
        sites = tuple(site for site in game.treasure_maps.values() if site.hunts)
        pool = game.treasure_hunts
        assert set(pool) == {*range(3502, 3520), 3602, 3603}
        played = set()
        with calendar(web.settings.game):
            first_reset = next_world_reset(2_000_000_000)
            for site in sites:
                role = create_role(game, ACCOUNT, f"Treasure{site.item_id}")
                for index in range(len(site.hunts)):
                    now = first_reset + index * DAY_SECONDS
                    day = world_day(now)
                    with web.transaction(write=True) as db:
                        character = game.role(ACCOUNT, role)
                        quest = global_treasure._open_hunt(db, character, site, pool, now)
                        assert quest is not None, (site.item_id, index)
                        key = quest.mission_id
                        assert key not in played
                        played.add(key)
                        assert missions.current_daily_attempt(db, role, key) == day
                        assert all(
                            global_treasure._open_hunt(db, character, other, pool, now + offset) is None
                            for other in sites
                            for offset in (0, DAY_SECONDS)
                        ), key
                        objective_completed(db, role, quest)
                    settle_after_objective(web, role, quest, day, allowed=True)
                    with web.transaction(write=True) as db:
                        assert all(
                            global_treasure._open_hunt(db, character, other, pool, now + offset) is None
                            for other in sites
                            for offset in (-DAY_SECONDS, 0)
                        ), key
        assert played == set(pool)
        print(f"treasure_daily_pool={sorted(played)}", flush=True)
