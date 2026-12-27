"""Verify the compiled tutorial against a paid native Paperclip rotation."""

from unittest.mock import patch

from acceptance_late_progression import ACCOUNT, ACCOUNTS, Clock, selected
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile

from pwm.db import missions, roles
from pwm.game.global_inventory import load_bag


def test_paperclip_training_after_ten_real_deliveries(tmp_path):
    """Report one completed route at Mopey Lee and pay the native item once."""
    clock = Clock(230000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "paperclip-2708.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        role = game.create_role(ACCOUNT, "PaperclipTrainee", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        mission = game.missions[7321]
        scene = game.scenes[mission.npc.scene_class]
        with game.world.transaction(write=True) as db:
            baseline = roles.owned_role(db, ACCOUNT, role)
            roles.save_role_progression(db, dict(baseline, level=26))
            assert roles.update_role_position(db, ACCOUNT, role, mission.npc.area.position, scene, scene.ground_profile)
            assert missions.accept(db, role, 297, missions.TURNED_IN, None)
            assert not any(item.item_id == 863 for item in load_bag(db, role).values())
        with selected(game, clock, role) as career:
            career.accept(7321)
            career.commit(7321, False)
            career.paperclip()
            assert career.stage(7321) == missions.COMPLETED
            career.walk(mission.turn_in_npc.area)
            career.commit(7321)
            career.commit(7321, False)
        with game.world.transaction() as db:
            assert [item.quantity for item in load_bag(db, role).values() if item.item_id == 863] == [1]
