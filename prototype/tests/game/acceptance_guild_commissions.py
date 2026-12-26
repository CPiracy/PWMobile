"""Exercise the compiled guild commission profile over native TCP."""

from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

import test_global_game as fixture
from acceptance_late_progression import CASE, Career, Clock, fields
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from sqlalchemy import text

from pwm.config.base import read_profile_document
from pwm.db import guild, missions, roles
from pwm.db.guild_commissions import paid_completions
from pwm.game import local_party
from pwm.game.global_combat import SHOW_DAMAGE, USE_SKILL
from pwm.game.global_game import LEAVE_COPY_SCENE
from pwm.game.global_guild_commissions import ENTER_BASE, LEAVE_BASE
from pwm.game.global_missions import MISSION_OPERATE_NPC, MISSION_SPECIAL_OPERATE, MissionArea
from pwm.game.global_world_time import DAY_SECONDS
from pwm.protocol.global_wire import LOGIN_RESULT

PACK = Path(__file__).resolve().parents[2] / "config/acceptance/quest-guild-commissions.toml"
ACCOUNTS = {"first": fixture.TEST_KEY, "second": fixture.OTHER_KEY}


class GuildCareer(Career):
    """Use the authenticated handler's dynamic scene view for an instance."""

    def scene(self):
        """Get the current assigned scene, retaining its exact room roster."""
        with self.game.connections_lock:
            for handler in self.game.connections:
                if (
                    handler.account is not None
                    and handler.account.id == self.account
                    and handler.role_id == self.role_id
                ):
                    return handler.scene
        return super().scene()


@contextmanager
def selected(game, clock, account, role):
    """Select a staged character's actual public scene using the regular login.

    Args:
        game: Active isolated game listener.
        clock: Synthetic time advanced by movement and combat.
        account: Local test account.
        role: Character selected for this proof.

    Yields:
        The connected character, including its dynamic scene.
    """
    with CASE.connect(game, CASE.ticket(game.world, ACCOUNTS[account])[1]) as client:
        CASE.take(client, LOGIN_RESULT)
        career = GuildCareer(game, client, clock, role, account)
        scene_class = career.role()["scene_class"]
        career.acknowledge(career.request(11271, (1, role)), scene_class)
        yield career


def stage_origins(game, role_ids, spec, *, real_approach):
    """Put separate level fixtures on a verified public approach to the entrance.

    Args:
        game: Isolated server running the full loaded profile.
        role_ids: Role IDs keyed by their local fixture accounts.
        spec: Authored encounter using a separate entry contact.
        real_approach: Use the existing public Safe for the sample round trip.
    """
    board = game.guild_commissions
    source = game.scenes[spec.entry_scene if spec.entry_scene != board.base.class_id else board.base.exit_to]
    if spec.entry_scene != source.class_id:
        point = source.spawn
    elif real_approach:
        point = source.recovery_point or source.spawn
    else:
        point = tuple(spec.entry_npc.position)
    with game.world.transaction(write=True) as db:
        for account, role in role_ids.items():
            assert roles.update_role_position(db, account, role, point, source, source.ground_profile)


def participate(career, actor_id):
    """Supply one validated hit on the invader before the peer clears the room.

    Args:
        career: First player in the admitted rescue group.
        actor_id: Exact shared target of this variant.
    """
    actor, wire, hp = career.shared_target(actor_id)
    skill = career.game.basic_attack_for(career.role())
    career.walk(MissionArea(actor.position, 0.8))
    career.clock.value += skill.effect.cooldown_ms / 1000 + 0.1
    packets = career.request(USE_SKILL, (1, skill.skill_id), (2, wire))
    (damage,) = (row[3] for row in fields(packets, SHOW_DAMAGE) if row[1] == wire)
    assert 0 < damage < hp


def play(careers, quest, today, *, closed_quota=None):
    """Complete one actual mission and verify each role's separate payout.

    Args:
        careers: Admitted role connections playing the task.
        quest: Native commission pulled from the installed profile.
        today: Clock value before staging ordinary objectives.
        closed_quota: A fourth commission to probe at the same board after paying.
    """
    key = quest.mission_id
    spec = quest.guild_commission
    board = careers[0].game.guild_commissions
    base = board.base.class_id
    holdings = [career.holdings() for career in careers]
    for career in careers:
        origin = career.scene().class_id
        career.acknowledge(career.request(ENTER_BASE), base)
        career.walk(quest.npc.area)
        career.accept(key)
        career.commit(key, False)
        if spec.entry_scene != base:
            career.acknowledge(career.request(LEAVE_BASE), origin)
        career.walk(board.contacted[key].area)
        career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, key)), spec.scene_class)
        assert career.stage(key) == missions.ACCEPTED
    instances = {career.scene().instance for career in careers}
    assert len(instances) == 1
    if spec.kind == "rescue":
        assert len(careers) == 2
        first, finisher = careers
        first.request(MISSION_OPERATE_NPC, (1, key), (3, 3), (4, spec.rescue_actor_id))
        assert first.stage(key) == missions.ACCEPTED
        participate(first, spec.targets[0])
    else:
        (finisher,) = careers
    for target in spec.targets:
        finisher.victory(*finisher.shared_target(target))
        if target != spec.targets[-1]:
            assert finisher.stage(key) == missions.ACCEPTED
    if spec.kind == "rescue":
        for career in careers:
            assert career.stage(key) == missions.ACCEPTED
            actor = next(npc for npc in career.scene().npcs if npc.server_id == spec.rescue_actor_id)
            career.walk(MissionArea(actor.position, spec.rescue_radius))
            career.request(MISSION_OPERATE_NPC, (1, key), (3, 3), (4, actor.server_id))
    for career, before in zip(careers, holdings, strict=True):
        assert career.stage(key) == missions.COMPLETED
        assert career.holdings() == before
        career.acknowledge(career.request(LEAVE_COPY_SCENE), spec.entry_scene)
        if spec.entry_scene != base:
            career.acknowledge(career.request(ENTER_BASE), base)
        career.walk(quest.turn_in_npc.area)
        career.commit(key)
        career.commit(key, False)
        career.accept(key, False)
        if closed_quota is not None:
            career.accept(closed_quota, False)
        assert career.stage(key) == missions.TURNED_IN
        payout = tuple(a - b for a, b in zip(career.holdings(), before, strict=True))
        assert payout == (quest.experience, quest.silver, quest.skill_soul)
    print(
        f"commission={key} kind={spec.kind} roles={len(careers)} "
        f"route={spec.entry_scene}:{spec.scene_class} instance={instances.pop()} time={today}",
        flush=True,
    )


def test_play_31_mounted_guild_commissions(tmp_path):
    """Submit all 31 variants at the native contacts and preserve the paid ledger."""
    profile = load_profile()
    database = tmp_path / "commission-2480.sqlite3"
    pack = read_profile_document(PACK)
    clock = Clock(220_000)
    ordinary_ids = [key for family in pack["families"] for key in (*family["fights"], *family["rescues"])]
    rescue_ids = [key for family in pack["families"] for key in family["rescues"]]
    all_ids = [*ordinary_ids, pack["clear"]["id"]]
    assert len(set(all_ids)) == 31
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game),
    ):
        players = {
            account: game.create_role(account, f"GuildTester{index}", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])[
                "id"
            ]
            for index, account in enumerate(ACCOUNTS, 1)
        }
        first, second = players.values()
        with game.world.transaction(write=True) as db:
            guild.enroll_leader(db, "Commission testers", first, "first", int(clock.value))
            group = guild.membership(db, first)["id"]
            guild.invite(db, group, second)
            assert guild.accept(db, group, second, "second", int(clock.value))
            party = local_party.create(db, first)
            local_party.join(db, second, party)
            db.execute(
                text("UPDATE global_role_stats SET level = 17 WHERE character_id IN (:first, :second)"),
                {
                    "first": first,
                    "second": second,
                },
            )
        for index, key in enumerate(all_ids):
            day_index, slot = divmod(index, pack["daily_quota"])
            if index and not slot:
                clock.value = 220_000 + day_index * DAY_SECONDS
            quest = game.missions[key]
            team = players if key in rescue_ids else {"first": first}
            stage_origins(game, team, quest.guild_commission, real_approach=key in (3701, 3708))
            with ExitStack() as stack:
                careers = [stack.enter_context(selected(game, clock, account, role)) for account, role in team.items()]
                play(careers, quest, clock.value, closed_quota=ordinary_ids[3] if index == 2 else None)
        with game.world.transaction() as db:
            assert {row["mission_id"] for row in paid_completions(db, first, all_ids)} == set(all_ids)
            assert {row["mission_id"] for row in paid_completions(db, second, all_ids)} == set(rescue_ids)
    with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), game.world.transaction() as db:
        assert len(paid_completions(db, first, all_ids)) == 31
        assert len(paid_completions(db, second, all_ids)) == 15
