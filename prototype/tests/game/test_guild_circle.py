"""Check the first guild circle against independently paid commissions."""

from dataclasses import replace
from functools import partial
from unittest.mock import patch

import test_global_game as fixture
from test_guild_commissions import BASE, COPY, ENTER_BASE, LEAVE_BASE, commission_profiles, enter, send
from test_lucky_star_skill import BAG, CRAFT
from test_personal_copy_trials import PUBLIC, SKILL, TARGETS, fields

from pwm.db import guild, missions
from pwm.db.craft import contribution_balance
from pwm.db.wallet import wallet_balance
from pwm.game.global_combat import USE_SKILL
from pwm.game.global_game import ENTER_SCENE_OK, LEAVE_COPY_SCENE, GlobalGameServer
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_OPERATE_NPC,
    MISSION_SPECIAL_OPERATE,
    MISSION_STATE,
)
from pwm.game.global_shop import SILVER_COIN
from pwm.protocol.global_wire import LOGIN_RESULT

GUIDE, CIRCLE = 1968, 1969


def test_guild_circle_requires_the_whole_day_roster_after_the_checked_guide(tmp_path):
    """Advance the guide only when enough distinct ordinary jobs have paid."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "guild-circle.sqlite3"
    source, (base, room), first, combat = commission_profiles("fight")
    first["action"]["guild_commission"]["contribution"] = 4
    craft = CRAFT | {"rank_up": CRAFT["rank_up"] | {"starting_contribution": 0}}
    original_combat = combat["targets"]
    actor_rows = {npc.server_id: npc for npc in room.npcs}
    quests = []
    opponents = dict.fromkeys((3701, 3706, 3707))
    for index, key in enumerate(opponents):
        offset = index * 20
        ids = [actor + offset for actor in TARGETS[0]]
        opponents[key] = ids
        quests.append(
            first
            | {
                "mission_id": key,
                "action": {"guild_commission": first["action"]["guild_commission"] | {"targets": ids}},
            }
        )
        if offset:
            room = replace(
                room,
                npcs=(
                    *room.npcs,
                    *(
                        replace(actor_rows[row["server_id"]], server_id=row["server_id"] + offset)
                        for row in original_combat
                    ),
                ),
            )
            combat = combat | {
                "targets": [
                    *combat["targets"],
                    *(row | {"server_id": row["server_id"] + offset} for row in original_combat),
                ]
            }
    circle = {
        "mission_id": CIRCLE,
        "scene_class": BASE,
        "npc": first["npc"],
        "prerequisite_id": None,
        "silver": 5,
        "action": {"guild_circle": {"guide_mission_id": GUIDE}},
    }
    tick = 1_000_000_000
    with (
        case.serve(
            source,
            extra_scenes=(base, room),
            quest=[*quests, circle],
            combat=combat,
            bag=BAG,
            craft=craft,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, scene_players=True),
        ) as (web, game),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: tick),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        web.clock = lambda: 200000
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "CircleLearner")
        case.read_scene(client, role)
        send(case, client, ENTER_SCENE_OK, ((1, 1),))
        with web.transaction(write=True) as db:
            guild.enroll_leader(db, "Circle Guild", role, "circle-guild", 200000)
        guide = ((1, GUIDE), (3, 3), (4, base.npcs[0].server_id))
        assert not fields(send(case, client, MISSION_OPERATE_NPC, guide), MISSION_STATE)
        enter(case, client, ENTER_BASE, BASE)
        assert fields(send(case, client, MISSION_ACCEPT, ((1, CIRCLE),)), MISSION_ACCEPT_RESULT) == [{2: 0}]
        assert fields(send(case, client, MISSION_OPERATE_NPC, guide), MISSION_STATE) == [{1: CIRCLE, 2: 0, 3: 1}]
        assert not fields(send(case, client, MISSION_OPERATE_NPC, guide), MISSION_STATE)
        for key, targets in opponents.items():
            assert fields(send(case, client, MISSION_ACCEPT, ((1, key),)), MISSION_ACCEPT_RESULT)[0][2] == 1
            enter(case, client, LEAVE_BASE, PUBLIC)
            enter(case, client, MISSION_SPECIAL_OPERATE, COPY, key)
            for actor in targets:
                tick += 2_000_000_000
                send(case, client, USE_SKILL, ((1, SKILL), (2, actor)))
            enter(case, client, LEAVE_COPY_SCENE, PUBLIC)
            enter(case, client, ENTER_BASE, BASE)
            assert fields(send(case, client, MISSION_COMMIT, ((1, CIRCLE),)), MISSION_COMMIT_RESULT) == [
                {1: CIRCLE, 2: 0}
            ]
            assert fields(send(case, client, MISSION_COMMIT, ((1, key),)), MISSION_COMMIT_RESULT) == [{1: key, 2: 1}]
        enter(case, client, LEAVE_BASE, PUBLIC)
        assert fields(send(case, client, MISSION_COMMIT, ((1, CIRCLE),)), MISSION_COMMIT_RESULT) == [{1: CIRCLE, 2: 1}]
        assert fields(send(case, client, MISSION_COMMIT, ((1, CIRCLE),)), MISSION_COMMIT_RESULT) == [{1: CIRCLE, 2: 0}]
        with web.transaction() as db:
            assert missions.mission_stage(db, role, CIRCLE) == missions.TURNED_IN
            assert wallet_balance(db, role, SILVER_COIN, 0) == 3 * first["silver"] + 5
            assert contribution_balance(db, role, 0) == 12
