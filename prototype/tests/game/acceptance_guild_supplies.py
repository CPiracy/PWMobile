"""Play a daily guild delivery and the associated mentor result across a server restart."""

from unittest.mock import patch

from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_guild_guide import prepare_mentor
from acceptance_late_progression import Clock
from acceptance_middle_reports import travel
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from acceptance_ring_refinement import purchase, supplies
from sqlalchemy import text
from test_guild_supplies import BOARD, CHANGED, CLAIM, DELIVER, INFO, PAID, replies

from pwm.db import guild, missions
from pwm.db.craft import contribution_balance
from pwm.db.wallet import save_wallet_balance
from pwm.game.global_guild_commissions import ENTER_BASE, LEAVE_BASE
from pwm.game.global_missions import MissionArea
from pwm.game.global_shop import SILVER_COIN
from pwm.game.global_world_time import DAY_SECONDS

ASSIGNMENT = 5262


def enroll(game, clock):
    """Prepare a funded level-40 member with one real, accepted assignment.

    Args:
        game: Active world with the combined guild configuration.
        clock: Controlled world clock.

    Returns:
        ID of the newly enrolled student.
    """
    model = {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}
    student = game.create_role("first", "SupplyStudent", model, [42, 131])["id"]
    teacher = game.create_role("second", "SupplyTeacher", model, [42, 131])["id"]
    with game.world.transaction(write=True) as db:
        guild.enroll_leader(db, "Supply Guild", student, "guild-supply", int(clock.value))
        db.execute(
            text("UPDATE global_role_stats SET level = 40 WHERE character_id IN (:student, :teacher)"),
            {"student": student, "teacher": teacher},
        )
        assert missions.accept(db, teacher, game.mentor.mentor_prerequisite, missions.TURNED_IN, None)
        save_wallet_balance(db, student, SILVER_COIN, 1000)
    prepare_mentor(game, student, teacher, enroll=True, assignment=ASSIGNMENT)
    return student


def buy_list(career):
    """Use regular money and the public workshop, without directly creating deliveries.

    Args:
        career: The active student with an empty order.
    """
    vendor = career.game.shop
    travel(career, vendor.scene_class)
    actor = next(npc for npc in career.scene().npcs if npc.data_id == vendor.npc_data_id)
    career.walk(MissionArea(actor.position, vendor.radius))
    for slot in career.game.guild_supplies.profile.slots:
        purchase(career, slot.item_id, slot.quantity)
    assert career.holdings()[1] == 887


def deliver(career, start, end):
    """Complete an interval at the guild NPC and preserve the board across logins.

    Args:
        career: Connected guild member.
        start: Number of already delivered supplies.
        end: Number of filled slots expected after the last operation.

    Returns:
        Public return scene.
    """
    contact = career.game.guild_supplies.contact
    origin = career.scene().class_id
    career.acknowledge(career.request(ENTER_BASE), contact.scene_class)
    assert not replies(career.request(INFO), BOARD)
    career.walk(contact.area)
    (before,) = replies(career.request(INFO), BOARD)
    assert len(before.f1) == 8 and [slot.f3 for slot in before.f1] == [1] * start + [0] * (8 - start)
    assert before.f3 == (1 if start else 0)
    for slot in before.f1[start:end]:
        stack = next(item for item in supplies(career) if item.item_id == slot.f2)
        fields = ((1, stack.guid), (2, slot.f1))
        (change,) = replies(career.request(DELIVER, *fields), CHANGED)
        assert change.f1.f1 == slot.f1 and change.f1.f3 == slot.f4
        assert not replies(career.request(DELIVER, *fields), CHANGED)
        assert career.stage(ASSIGNMENT) == missions.ACCEPTED
    (claim,) = replies(career.request(CLAIM), PAID)
    assert claim.f1 == (3 if end == 8 else 1)
    assert not replies(career.request(CLAIM), PAID)
    career.acknowledge(career.request(LEAVE_BASE), origin)
    return origin


def test_supply_milestones_and_mentor_credit_after_restart(tmp_path):
    """Buy eight orders, claim two unpaid tiers together and report the resulting event once."""
    profile = load_profile()
    database = tmp_path / "supply.sqlite3"
    clock = Clock(220_000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
    ):
        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game):
            student = enroll(game, clock)
            with selected(game, clock, "first", student) as career:
                assert career.stage(ASSIGNMENT) == missions.ACCEPTED
                buy_list(career)
                deliver(career, 0, 3)
                assert career.stage(ASSIGNMENT) == missions.ACCEPTED
                with game.world.transaction() as db:
                    assert contribution_balance(db, student, 0) == 14
        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game):
            with selected(game, clock, "first", student) as career:
                deliver(career, 3, 8)
                assert career.stage(ASSIGNMENT) == missions.COMPLETED
                with game.world.transaction() as db:
                    assert contribution_balance(db, student, 0) == 65
                quest = game.missions[ASSIGNMENT]
                travel(career, quest.scene_class)
                career.walk(quest.turn_in_npc.area)
                xp, silver, soul = career.holdings()
                career.commit(ASSIGNMENT)
                career.commit(ASSIGNMENT, False)
                assert career.holdings() == (xp + quest.experience, silver + quest.silver, soul)
                assert career.stage(ASSIGNMENT) == missions.TURNED_IN
                clock.value += DAY_SECONDS
                contact = game.guild_supplies.contact
                career.acknowledge(career.request(ENTER_BASE), contact.scene_class)
                career.walk(contact.area)
                (reset,) = replies(career.request(INFO), BOARD)
                assert not reset.f3 and not any(slot.f3 for slot in reset.f1)
                assert not replies(career.request(CLAIM), PAID)
                with game.world.transaction() as db:
                    assert contribution_balance(db, student, 0) == 65
