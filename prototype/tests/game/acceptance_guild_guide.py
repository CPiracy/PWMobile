"""Play the guild circle, Lucky Star guide and ten separately paid mentor jobs."""

from unittest.mock import patch

from acceptance_guild_commissions import ACCOUNTS, PACK, play, selected, stage_origins
from acceptance_late_progression import Clock, fields
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from sqlalchemy import text

from pwm.config.base import read_profile_document
from pwm.db import guild, missions, roles
from pwm.db.craft import contribution_balance
from pwm.db.guild_commissions import paid_completions
from pwm.db.wallet import save_wallet_balance, wallet_balance
from pwm.game import local_mentor
from pwm.game.global_craft import LIFE_SKILL_LEVEL_UP, LIFE_SKILL_LEVEL_UP_RESULT, LUCKY_STAR
from pwm.game.global_guild_commissions import ENTER_BASE, LEAVE_BASE
from pwm.game.global_missions import MISSION_OPERATE_NPC
from pwm.game.global_shop import SILVER_COIN
from pwm.game.global_world_time import DAY_SECONDS

GUIDE, CIRCLE, SKILL, MENTOR = 1968, 1969, 643, 5261


def begin_circle(career, quest):
    """Complete the local guild introduction at the real issuing actor.

    Args:
        career: Acknowledged guild member at an existing public origin.
        quest: Native circle guide identifying the base manager.
    """
    origin = career.scene().class_id
    career.acknowledge(career.request(ENTER_BASE), quest.scene_class)
    career.walk(quest.npc.area)
    actor = next(npc for npc in career.scene().npcs if npc.data_id == quest.npc.data_id)
    career.request(MISSION_OPERATE_NPC, (1, GUIDE), (3, 3), (4, actor.server_id))
    assert career.stage(CIRCLE) == missions.ACCEPTED
    career.acknowledge(career.request(LEAVE_BASE), origin)


def prepare_mentor(game, student, teacher, *, enroll, assignment=MENTOR):
    """Position a disposable career at the mentor's supported contact.

    Args:
        game: Active full world.
        student: Owner of the assignment.
        teacher: Instructor previously qualified by the baseline introduction.
        enroll: Whether to publish and accept the native assignment through its local board.
        assignment: Listening task to enroll at the mentor's contact.
    """
    quest = game.missions[assignment]
    scene = game.scenes[quest.scene_class]
    with game.world.transaction(write=True) as db:
        assert roles.update_role_position(db, "first", student, quest.npc.area.position, scene, scene.ground_profile)
        if not enroll:
            return
        state = local_mentor.apply(
            db,
            game,
            game.mentor,
            "second",
            teacher,
            {"action": "invite", "apprentice_id": student, "request_key": "mentor-guild"},
        )
        pair = state["relationships"][0]["id"]
        local_mentor.apply(db, game, game.mentor, "first", student, {"action": "consent", "relationship_id": pair})
        state = local_mentor.apply(
            db,
            game,
            game.mentor,
            "second",
            teacher,
            {
                "action": "offer",
                "relationship_id": pair,
                "mission_id": assignment,
                "request_key": f"mentor-{assignment}",
            },
        )
        proposal = state["offers"][0]["id"]
        local_mentor.apply(db, game, game.mentor, "first", student, {"action": "enroll", "offer_id": proposal})


def train(career, quest, public_return):
    """Spend the native Lucky Star price after paying for the complete circle.

    Args:
        career: Character who completed the guild circle.
        quest: One-time circle guide being reported.
        public_return: Scene saved before the latest guild base visit.
    """
    career.commit(quest.mission_id)
    assert career.stage(SKILL) == missions.ACCEPTED
    career.commit(SKILL, False)
    career.acknowledge(career.request(LEAVE_BASE), public_return)
    before = career.holdings()
    with career.game.world.transaction() as db:
        contribution = contribution_balance(db, career.role_id, 0)
    body = career.request(LIFE_SKILL_LEVEL_UP, (1, LUCKY_STAR))
    assert fields(body, LIFE_SKILL_LEVEL_UP_RESULT) == [{1: LUCKY_STAR, 2: 1, 3: contribution - 1}]
    assert career.holdings()[1] == before[1] - 1000
    assert career.stage(SKILL) == missions.COMPLETED
    career.commit(SKILL)
    career.commit(SKILL, False)


def test_play_the_guild_circle_and_ten_new_mentor_results(tmp_path):
    """Play from the guild introduction to both native payouts after independent jobs."""
    profile = load_profile()
    database = tmp_path / "guild-guide.sqlite3"
    pack = read_profile_document(PACK)
    clock = Clock(220_000)
    jobs = [key for family in pack["families"] for key in family["fights"]][:11]
    assert len(set(jobs)) == 11
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game),
    ):
        student = game.create_role("first", "GuildStudent", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        teacher = game.create_role("second", "GuildTeacher", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        with game.world.transaction(write=True) as db:
            guild.enroll_leader(db, "Guild teaching", student, "guild-guide", int(clock.value))
            db.execute(
                text("UPDATE global_role_stats SET level = 22 WHERE character_id IN (:student, :teacher)"),
                {
                    "student": student,
                    "teacher": teacher,
                },
            )
            assert missions.accept(db, teacher, game.mentor.mentor_prerequisite, missions.TURNED_IN, None)
            save_wallet_balance(db, student, SILVER_COIN, 1000)
        cohort = {"first": student}
        circle = game.missions[CIRCLE]
        for index, key in enumerate(jobs):
            if index == 1:
                prepare_mentor(game, student, teacher, enroll=True)
            day, slot = divmod(index, pack["daily_quota"])
            if index and not slot:
                clock.value = 220_000 + day * DAY_SECONDS
            quest = game.missions[key]
            stage_origins(game, cohort, quest.guild_commission, real_approach=index == 0)
            with selected(game, clock, "first", student) as career:
                if index == 0:
                    begin_circle(career, circle)
                play([career], quest, clock.value, closed_quota=jobs[3] if index == 2 else None)
                assert career.stage(MENTOR) == (
                    None if index == 0 else missions.COMPLETED if index == 10 else missions.ACCEPTED
                )
                if 1 <= index < 10:
                    with game.world.transaction() as db:
                        assert missions.active_objective_count(db, student, MENTOR) == index
                if index == 2:
                    assert career.stage(CIRCLE) == missions.COMPLETED
                    train(career, circle, quest.guild_commission.entry_scene)
                if index > 2:
                    assert career.stage(CIRCLE) == missions.TURNED_IN
        prepare_mentor(game, student, teacher, enroll=False)
    with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game):
        with selected(game, clock, "first", student) as career:
            assert career.stage(SKILL) == missions.TURNED_IN
            assert career.stage(MENTOR) == missions.COMPLETED
            with game.world.transaction() as db:
                assert len(paid_completions(db, student, jobs)) == 11
                assert (MENTOR, missions.COMPLETED, 10) in [tuple(row) for row in missions.snapshot(db, student)]
                assert contribution_balance(db, student, 0) == 43
                silver = wallet_balance(db, student, SILVER_COIN, 0)
            career.commit(MENTOR)
            career.commit(MENTOR, False)
        with game.world.transaction() as db:
            assert wallet_balance(db, student, SILVER_COIN, 0) == silver + game.missions[MENTOR].silver
