"""Exercise the craftsman's pickup, timed work and private defense."""

from unittest.mock import patch

from acceptance_late_progression import ACCOUNTS, Clock, selected
from acceptance_letters import prepare_recipient
from acceptance_profile import load_profile, serve_profile
from test_read_message_quest import packets_through_heartbeat

from pwm.db import missions
from pwm.game.global_missions import MISSION_STATE_REQUEST


def test_recover_material_work_at_the_forge_and_defend_it(tmp_path):
    """Require the pickup and elapsed time before paying the private victory once."""
    profile, database = load_profile(), tmp_path / "defense.sqlite3"
    clock = Clock(1000)
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game),
    ):
        actor = prepare_recipient(game, "Anvil", 120, (2346, 1957))
        objective = game.missions[2349].copy_scene
        (enemy,) = objective.defeat_targets
        room = game.scenes[objective.scene_class]
        assert next(npc.data_id for npc in room.npcs if npc.server_id == enemy) == 6344
        with selected(game, clock, actor) as career:
            career.walk(game.missions[2349].npc.area)
            career.accept(2349, False)
            career.finish(2347)
            career.accept(2348, False)
            before = career.holdings()
            (site,) = game.missions[2348].area_prerequisite.areas
            career.walk(site, require_step=True)
            career.request(MISSION_STATE_REQUEST, (1, 2348), (2, 0), (3, missions.ACCEPTED))
            clock.value += 1.9
            career.request(MISSION_STATE_REQUEST, (1, 2348), (2, 0), (3, missions.COMPLETED))
            with game.world.transaction() as connection:
                assert not missions.area_receipts(connection, actor, 2348)
            clock.value += 0.2
            career.request(MISSION_STATE_REQUEST, (1, 2348), (2, 0), (3, missions.COMPLETED))
            career.finish(2348)
            assert career.holdings() == before
            career.finish(2349)
            paid = career.holdings()
            assert tuple(b - a for a, b in zip(before, paid, strict=True)) == (8, 12, 0)
    with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock, actor) as career:
        assert all(career.stage(key) == missions.TURNED_IN for key in (2347, 2348, 2349))
        career.accept(2349, False)
        career.commit(2349, False)
        assert career.holdings() == paid
        career.walk(game.missions[2350].npc.area)
        career.accept(2350)
        career.commit(2350, False)
        clock.value += 6.1
        packets_through_heartbeat(career.client)
        career.commit(2350)
        career.commit(2350, False)
        assert tuple(b - a for a, b in zip(paid, career.holdings(), strict=True)) == (1, 1, 0)
