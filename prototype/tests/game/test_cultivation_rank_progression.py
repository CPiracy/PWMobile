"""Verify trial-backed cultivation progression through the ordinary game actions."""

from dataclasses import replace
from functools import partial

import test_global_game as fixture
from test_compiled_cultivation_reports import NPC, PARENTS, REPORTS, TRIAL, game_profiles

from pwm.config.acceptance import acceptance_gaps
from pwm.db.missions import TURNED_IN, mission_stage
from pwm.db.wallet import wallet_balance
from pwm.game.global_game import CULTIVATION_TRIAL_ENTER, GlobalGameServer
from pwm.game.global_shop import SILVER_COIN
from pwm.protocol.catalog import command_type


def test_earned_rank_transitions_keep_the_previous_rank_and_survive_restart(tmp_path):
    """Require a played trial at its earned level and retain reports for lower ranks."""
    origin, first_copy, quests = game_profiles()
    later_trial, later_copy = 103, replace(first_copy, class_id=8)
    rival_trial, rival_copy = 105, replace(first_copy, class_id=9)
    trial = quests.pop(0)
    first_parent = quests[0]
    trial["action"]["copy_scene"]["min_level"] = 3
    trial["action"]["copy_scene"]["enter_on_accept"] = False
    trial["action"]["copy_scene"]["events"] = [{"interaction": {"position": list(first_copy.spawn), "radius": 0.2}}]
    trial["prerequisite_id"] = first_parent["mission_id"]
    xp_mission = 104
    quests.extend(
        [
            dict(first_parent, mission_id=xp_mission, experience=6),
            trial,
            *(
                dict(
                    trial,
                    mission_id=key,
                    action={"copy_scene": trial["action"]["copy_scene"] | {"scene_class": room.class_id}},
                )
                for key, room in ((later_trial, later_copy), (rival_trial, rival_copy))
            ),
            dict(
                first_parent,
                mission_id=REPORTS[0],
                prerequisite_id=PARENTS[0],
                experience=0,
                silver=17,
                action={"reach_cultivation": 11, "cultivation_trial_id": TRIAL},
            ),
            dict(
                first_parent,
                mission_id=REPORTS[1],
                prerequisite_id=PARENTS[0],
                silver=17,
                action={"reach_cultivation": 21, "cultivation_trial_id": rival_trial},
            ),
        ]
    )
    cultivation = {
        "ranks": [
            {"rank_id": 1, "level": 11, "camp": -1, "trial_missions": [TRIAL]},
            {"rank_id": 2, "level": 21, "camp": 0, "previous_rank": 1, "trial_missions": [later_trial]},
            {"rank_id": 3, "level": 21, "camp": 1, "previous_rank": 1, "trial_missions": [rival_trial]},
        ]
    }
    settings = {
        "quest": quests,
        "starting_stats": fixture.LAB_STARTING_STATS,
        "extra_scenes": (first_copy, later_copy, rival_copy),
        "game_factory": partial(GlobalGameServer, cultivation=cultivation),
        "progression": {
            "automatic": {
                "max_auto_level": 4,
                "server_level": 4,
                "levels": {
                    str(level): {"exp_required": cost, "stat_increases_by_profession": {"1": {}}}
                    for level, cost in ((1, 2), (2, 4), (3, 10))
                },
            }
        },
    }
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "ranks.sqlite3"
    account = "local"
    assert isinstance(acceptance_gaps(origin, settings | {"cultivation": cultivation}), list)
    with case.serve(origin, **settings) as (world, game):
        create = {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}
        role = game.create_role(account, "RankOwner", create, [42, 131])["id"]
        stranger = game.create_role(account, "RankWitness", create, [42, 131])["id"]
        assert game.missions[TRIAL].npc.data_id == NPC
        assert game.change_mission(account, role, game.missions[TRIAL], commit=False) is None
        assert game.change_mission(account, role, game.missions[PARENTS[0]], commit=False)
        assert game.change_mission(account, role, game.missions[PARENTS[0]], commit=True)
        assert game.role(account, role)["level"] == 1
        assert game.change_mission(account, role, game.missions[TRIAL], commit=False) is None
        for character in (role, stranger):
            assert game.change_mission(account, character, game.missions[xp_mission], commit=False)
            assert game.change_mission(account, character, game.missions[xp_mission], commit=True)
        assert game.role(account, role)["level"] == 3
        assert game.role(account, stranger)["level"] == 3
        assert game.change_mission(account, stranger, game.missions[TRIAL], commit=False) is None
        assert game.change_mission(account, role, game.missions[REPORTS[0]], commit=False)
        assert game.change_mission(account, role, game.missions[REPORTS[0]], commit=True) is None
        assert game.change_mission(account, role, game.missions[later_trial], commit=False) is None
        for mission, copy, rank in ((TRIAL, first_copy, 11), (later_trial, later_copy, 21)):
            quest = game.missions[mission]
            trigger = quest.copy_scene.events[0].request
            packet = command_type(CULTIVATION_TRIAL_ENTER)(f1=rank)
            assert game.cultivation_entry(role, origin.class_id, packet, packet.SerializeToString()) is None
            assert game.change_mission(account, role, quest, commit=False)
            assert game.cultivation_entry(role, origin.class_id, packet, packet.SerializeToString()) == mission
            assert game.cultivation_entry(stranger, origin.class_id, packet, packet.SerializeToString()) is None
            assert game.change_mission(account, role, game.missions[rival_trial], commit=False) is None
            assert game.advance_copy_event(account, role, quest, trigger) is None
            assert game.persist_scene_entry(account, game.role(account, role), copy, position=copy.spawn)
            assert game.advance_copy_event(account, role, quest, (trigger[0], b"")) is None
            assert game.advance_copy_event(account, role, quest, trigger) is not None
            assert game.advance_copy_event(account, role, quest, trigger) is None
            assert game.earned_cultivation_level(role) == rank
            assert game.earned_cultivation_level(stranger) == 0
        assert game.change_mission(account, role, game.missions[rival_trial], commit=False) is None
        assert game.change_mission(account, role, game.missions[REPORTS[1]], commit=False)
        assert game.change_mission(account, role, game.missions[REPORTS[1]], commit=True) is None
        assert game.change_mission(account, role, game.missions[REPORTS[0]], commit=True)
        assert game.change_mission(account, role, game.missions[REPORTS[0]], commit=True) is None
        assert game.role(account, role)["level"] == 3
        with world.transaction() as database:
            assert mission_stage(database, role, REPORTS[0]) == TURNED_IN
            assert wallet_balance(database, role, SILVER_COIN, 0) == 17
    with case.serve(origin, **settings) as (world, game):
        assert game.earned_cultivation_level(role) == 21
        assert game.earned_cultivation_level(stranger) == 0
        with world.transaction() as database:
            rank = game.cultivation_ranks.earned(database, role)
            assert (rank.rank_id, rank.camp) == (2, 0)
            assert mission_stage(database, role, REPORTS[0]) == TURNED_IN
            assert wallet_balance(database, role, SILVER_COIN, 0) == 17
