"""Verify trial-backed cultivation progression through the ordinary game actions."""

from dataclasses import replace
from functools import partial

import pytest
import test_global_game as fixture
from test_compiled_cultivation_reports import NPC, PARENTS, REPORTS, TRIAL, game_profiles

from pwm.config.acceptance import acceptance_gaps
from pwm.db import missions as mission_store
from pwm.db import roles as role_store
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN, mission_stage
from pwm.db.wallet import wallet_balance
from pwm.game.global_cultivation import CultivationRanks
from pwm.game.global_game import CULTIVATION_TRIAL_ENTER, GlobalGameServer
from pwm.game.global_missions import parse_missions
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


@pytest.mark.parametrize(
    "profession,level,legacy,native,previous,allowed",
    [
        (4, 28, True, False, False, True),
        (4, 28, False, True, True, False),
        (8, 28, True, True, True, False),
        (8, 29, False, True, True, True),
        (8, 29, True, False, True, False),
        (8, 29, False, True, False, False),
    ],
)
def test_legacy_clear_keeps_its_admission_and_waits_for_the_rank_floor(
    monkeypatch, profession, level, legacy, native, previous, allowed
):
    """Keep the original battle route while enforcing a level for rank state and new entry."""
    _, room, quests = game_profiles()
    trial = quests[0]
    trial["action"]["copy_scene"]["enter_on_accept"] = False
    trial["action"]["copy_scene"]["events"] = [{"interaction": {"position": list(room.spawn), "radius": 0.2}}]
    later_trial = 103
    gate = dict(trial, mission_id=later_trial, prerequisite_any_of=list(PARENTS))
    del gate["prerequisite_id"]
    report = dict(quests[1], mission_id=REPORTS[0], action={"reach_cultivation": 11, "cultivation_trial_id": TRIAL})
    rules = parse_missions([*quests, gate, report])
    ranks = CultivationRanks(
        [
            {"rank_id": 1, "level": 11, "camp": -1, "trial_missions": [TRIAL]},
            {
                "rank_id": 2,
                "level": 21,
                "camp": -1,
                "previous_rank": 1,
                "trial_missions": [later_trial],
                "min_role_level": 29,
                "legacy_admission": {"prerequisite_id": PARENTS[0], "professions": [4]},
            },
        ],
        rules,
    )
    saved = {}
    if native:
        saved[PARENTS[1]] = TURNED_IN
    if legacy:
        saved[PARENTS[0]] = TURNED_IN
    if previous:
        saved[TRIAL] = TURNED_IN
    role = {"level": level, "profession": profession}
    monkeypatch.setattr(
        mission_store, "access_stages", lambda _db, _id, keys: {key: saved[key] for key in keys if key in saved}
    )
    monkeypatch.setattr(mission_store, "mission_stage", lambda _db, _id, key: saved.get(key))
    monkeypatch.setattr(role_store, "mission_access_role", lambda _db, _id: role)

    assert ranks.allows_trial(None, 1, later_trial) == allowed
    saved[later_trial] = ACCEPTED
    assert not ranks.allows_trial(None, 1, later_trial)
    assert ranks.allows_trial(None, 1, later_trial, entering=True) == allowed

    saved.update({TRIAL: TURNED_IN, later_trial: COMPLETED})
    assert ranks.earned(None, 1).level == (11 if level < 29 else 21)
    saved[later_trial] = TURNED_IN
    assert ranks.earned(None, 1).level == (11 if level < 29 else 21)
    role["level"] = 29
    assert ranks.earned(None, 1).level == 21
    assert ranks.report_level_from_stages(ranks.trial_stages(None, 1), rules[REPORTS[0]]) == 11


@pytest.mark.parametrize(
    ("legacy", "profession", "allowed"),
    [(183, 6, True), (1986, 6, True), (1986, 4, False), (2251, 6, False), (None, 6, False)],
)
def test_second_legacy_path_preserves_the_original_professions_and_rank_gate(monkeypatch, legacy, profession, allowed):
    """Keep both local stories without treating the new report as an early battle permit."""
    _, room, quests = game_profiles()
    trial = quests[0]
    trial["action"]["copy_scene"]["enter_on_accept"] = False
    trial["action"]["copy_scene"]["events"] = [{"interaction": {"position": list(room.spawn), "radius": 0.2}}]
    gate = dict(trial, mission_id=2244, prerequisite_any_of=[183, 1986, 2251])
    del gate["prerequisite_id"]
    legacy_route = {"prerequisite_id": 183, "alternative_ids": [1986], "professions": [6]}
    second = {
        "rank_id": 10,
        "level": 81,
        "camp": 1,
        "previous_rank": 1,
        "trial_missions": [2244],
        "min_role_level": 79,
        "legacy_admission": legacy_route,
    }
    definitions = [{"rank_id": 1, "level": 11, "camp": -1, "trial_missions": [TRIAL]}, second]
    admissions = [dict(quests[1], mission_id=key) for key in gate["prerequisite_any_of"]]
    rules = parse_missions([*quests, *admissions, gate])
    ranks = CultivationRanks(definitions, rules)
    saved = {legacy: TURNED_IN} if legacy else {}
    monkeypatch.setattr(
        mission_store, "access_stages", lambda _db, _id, keys: {k: saved[k] for k in keys if k in saved}
    )
    monkeypatch.setattr(mission_store, "mission_stage", lambda _db, _id, key: saved.get(key))
    monkeypatch.setattr(role_store, "mission_access_role", lambda *_: {"level": 20, "profession": profession})
    assert ranks.allows_trial(None, 1, 2244) == allowed
    for alternatives in ([183], [777], [1986, 2251]):
        legacy_route["alternative_ids"] = alternatives
        with pytest.raises(ValueError):
            CultivationRanks(definitions, rules)
