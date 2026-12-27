"""Exercise a one-time field assignment across real respawns and a server restart."""

from functools import partial
from unittest.mock import patch

from acceptance_late_progression import Clock, fields, selected
from acceptance_middle_reports import travel
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from test_global_game import ACCOUNTS, TEST_KEY

from pwm.db import missions
from pwm.db.roles import save_role_progression
from pwm.game.global_missions import MISSION_COMMIT_RESULT, MISSION_OPERATE_NPC

REQUEST, HUNT = 2141, 2142


def test_full_camp_patrol_rewards_only_the_five_hundredth_defeat(tmp_path):
    """Stop one short, restart, earn the only payout and try another respawn.

    Args:
        tmp_path: Isolated campaign database directory.
    """
    clock = Clock(1_810_000_000.0)
    serve = partial(serve_profile, load_profile(), tmp_path / "camp.sqlite", ACCOUNTS, clock=clock)
    connect = partial(selected, account="local", ticket=TEST_KEY)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
    ):
        with serve() as (_, game):
            role = game.create_role("local", "Guardian", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            with connect(game, clock, role) as career:
                travel(career, 34)
                guard = game.missions[REQUEST].npc
                career.walk(guard.area)
                career.accept(REQUEST, False)
                with game.world.transaction(write=True) as db:
                    save_role_progression(db, dict(career.role(), level=55))
                career.accept(HUNT, False)
                career.accept(REQUEST)
                if career.stage(REQUEST) == missions.ACCEPTED:
                    (actor,) = (npc.server_id for npc in career.scene().npcs if npc.data_id == guard.data_id)
                    career.request(MISSION_OPERATE_NPC, (1, REQUEST), (3, 3), (4, actor))
                career.commit(REQUEST)
                assert career.stage(HUNT) == missions.ACCEPTED
                hunters = [
                    npc.server_id
                    for npc in career.scene().npcs
                    if npc.data_id == game.missions[HUNT].loot.npc_data_id
                    and (34, npc.server_id) in game.combat_targets
                ]
                assert len(hunters) >= 2
                before = career.holdings()
                for index in range(499):
                    result = career.victory(*career.shared_target(hunters[index % len(hunters)], respawn=True))
                    assert not fields(result, MISSION_COMMIT_RESULT)
                career.commit(HUNT, False)
                assert career.holdings() == before
        with serve() as (_, game), connect(game, clock, role) as career:
            with game.world.transaction() as db:
                assert (HUNT, missions.ACCEPTED, 499) in list(missions.snapshot(db, role))
            result = career.victory(*career.shared_target(hunters[1], respawn=True))
            assert fields(result, MISSION_COMMIT_RESULT) == [{1: HUNT, 2: 1}]
            assert career.stage(HUNT) == missions.TURNED_IN
            career.accept(HUNT, False)
            career.commit(HUNT, False)
            career.victory(*career.shared_target(hunters[1], respawn=True))
            assert career.holdings() == (before[0] + 15, before[1] + 22, before[2])
