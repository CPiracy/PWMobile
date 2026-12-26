"""Prove the frozen village rescue and connected wisp battle over loopback."""

from unittest.mock import patch

from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from sqlalchemy import text

from pwm.db import missions, roles
from pwm.game.global_missions import MISSION_STATE_REQUEST

PRIOR, RESCUE, FIGHT = 3292, 3293, 3294


def interact(career, state):
    """Send the client's real timed interaction message."""
    return career.request(MISSION_STATE_REQUEST, (1, RESCUE), (2, 0), (3, state))


def test_native_frozen_villagers_and_wisp_pay_once(tmp_path):
    """Report the existing branch, rescue three actors and defeat the matching wisp."""
    clock = Clock(580_000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "frozen-villagers.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        role = game.create_role("first", "FrozenGuide", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        prior, rescue, fight = (game.missions[key] for key in (PRIOR, RESCUE, FIGHT))
        source = game.scenes[prior.scene_class]
        with game.world.transaction(write=True) as db:
            assert missions.accept(db, role, prior.prerequisite_id, missions.TURNED_IN, None)
            assert missions.accept(db, role, PRIOR, missions.COMPLETED, None)
            assert roles.update_role_position(db, "first", role, source.spawn, source, source.ground_profile)
            db.execute(text("UPDATE global_role_stats SET level = 99 WHERE character_id = :role"), {"role": role})
        with selected(game, clock, "first", role) as career:
            career.walk(prior.turn_in_npc.area)
            career.commit(PRIOR)
            assert career.stage(RESCUE) == missions.ACCEPTED
            assert career.stage(FIGHT) is None
            career.transfer(6)
            career.transfer(298)
            starts = career.holdings()
            objects = rescue.pickup_prerequisite.targets[0].objects
            assert len(objects) == 3
            for index, obj in enumerate(objects, 1):
                career.walk(obj.area, pickup=True)
                interact(career, missions.COMPLETED)
                with game.world.transaction() as db:
                    assert len(missions.pickup_receipts(db, role, RESCUE)) == index - 1
                interact(career, missions.ACCEPTED)
                clock.value += obj.seconds
                interact(career, missions.COMPLETED)
                with game.world.transaction() as db:
                    assert len(missions.pickup_receipts(db, role, RESCUE)) == index
                interact(career, missions.COMPLETED)
                if index < len(objects):
                    assert career.stage(RESCUE) == missions.ACCEPTED
                    assert career.stage(FIGHT) is None
            assert career.stage(RESCUE) == missions.TURNED_IN
            assert career.stage(FIGHT) == missions.ACCEPTED
            career.commit(RESCUE, False)
            career.commit(FIGHT, False)
        with selected(game, clock, "first", role) as career:
            assert career.stage(FIGHT) == missions.ACCEPTED
            (((_, target_id), target),) = (
                (key, t) for key, t in game.combat_targets.items() if t.requires_mission == FIGHT
            )
            actor = next(npc for npc in career.scene().npcs if npc.server_id == target_id)
            assert actor.data_id == fight.loot.npc_data_id == 6514
            career.victory(actor, target_id, target.hp)
            assert career.stage(FIGHT) == missions.TURNED_IN
            career.commit(FIGHT, False)
            paid = tuple(new - old for new, old in zip(career.holdings(), starts, strict=True))
            assert paid == tuple(
                sum(getattr(q, key) for q in (rescue, fight)) for key in ("experience", "silver", "skill_soul")
            )
