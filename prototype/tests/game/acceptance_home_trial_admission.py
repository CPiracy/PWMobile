"""Exercise ordinary Homestead trial admissions and saved progress over TCP."""

from unittest.mock import patch

from acceptance_homestead_quests import enter_home, finish, home_guid, operation
from acceptance_late_progression import Clock, fields, selected
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from test_global_game import ACCOUNTS, OTHER_KEY, TEST_KEY

from pwm.db import missions
from pwm.db.roles import owned_role, save_role_progression
from pwm.game import global_home_quests as work
from pwm.game.global_ground_items import DROP_ITEM_INFO, PICKUP_ITEM, PICKUP_RESULT


def prepare(game, account, name, profession, level, *, stage=None):
    """Restore the paid introduction and an optional older in-progress trial."""
    source = game.scenes[11]
    role = game.create_role(account, name, {2: 0, 3: profession, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
    game.save_position(account, role, tuple(source.spawn), scene=source)
    with game.world.transaction(write=True) as db:
        save_role_progression(db, dict(owned_role(db, account, role), level=level))
        assert missions.accept(db, role, 5576, missions.TURNED_IN, None)
        if stage is not None:
            assert missions.accept(db, role, 5577, stage, None)
    return role


def test_native_home_trial_keeps_old_admission_and_opens_next_lessons(tmp_path):
    """Open the manual trial for an excluded creation model and preserve an old one."""
    clock = Clock(1797987600.0)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "home-trial.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        player = prepare(game, "local", "HomeTrialNew", 0, 79)
        veteran = prepare(game, "second", "HomeTrialOld", 4, 1, stage=missions.ACCEPTED)
        trial, supply, visit = (game.missions[key] for key in (5577, 5578, 5579))
        with selected(game, clock, player, account="local", ticket=TEST_KEY) as career:
            assert career.role()["profession"] == 0
            assert career.stage(5577) is None
            career.walk(trial.npc.area)
            career.accept(5577)
            career.commit(5577, False)
            career.finish_objective(trial)
            career.walk(trial.turn_in_npc.area)
            finish(career, 5577)
            assert career.stage(5578) is None
            career.transfer(supply.scene_class)
            career.walk(supply.npc.area)
            career.accept(5578)
            career.commit(5578, False)
            (source,) = (npc for npc in career.scene().npcs if npc.data_id == supply.item_operation.source_id)
            loot = career.victory(*career.shared_target(source.server_id))
            (drop,) = (row[1] for row in fields(loot, DROP_ITEM_INFO) if row[3] == supply.item_operation.item_id)
            assert fields(career.request(PICKUP_ITEM, (1, drop)), PICKUP_RESULT) == [{1: drop, 2: 0}]
            career.walk(supply.turn_in_npc.area)
            finish(career, 5578)
            career.transfer(trial.scene_class)
            career.transfer(visit.scene_class)
            career.walk(visit.npc.area)
            career.accept(5579)
            assert career.stage(5558) is None
            enter_home(career, player, home_guid(game, player), before_ack=(5579, missions.ACCEPTED))
            finish(career, 5579)
            assert career.stage(5558) == missions.ACCEPTED
            assert career.stage(5559) is None
            guid = home_guid(game, player)
            zone = game.home_scene.home_work.production[0].zone
            assert operation(career, work.UNLOCK_ZONE, guid, zone, response=work.ZONE_UNLOCKED)
            finish(career, 5558)
            assert career.stage(5559) == missions.ACCEPTED
        with selected(game, clock, veteran, account="second", ticket=OTHER_KEY) as career:
            assert career.role()["level"] == 1
            assert career.stage(5577) == missions.ACCEPTED
            career.walk(trial.npc.area)
            career.finish_objective(trial)
            career.walk(trial.turn_in_npc.area)
            finish(career, 5577)
            assert career.stage(5578) is None
