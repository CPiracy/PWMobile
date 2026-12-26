"""Exercise the Lucky Star rank with its native request, cost and saved level."""

from functools import partial

import test_global_game as fixture
from protocol.fixture_fields import integer
from sqlalchemy import text
from test_guild_commissions import send
from test_personal_copy_trials import PUBLIC, START, fields, trial_profiles

from pwm.db.craft import contribution_balance
from pwm.db.wallet import save_wallet_balance, wallet_balance
from pwm.game.global_craft import LIFE_SKILL_LEVEL_UP, LIFE_SKILL_LEVEL_UP_RESULT, LIFE_SKILL_LEVELS
from pwm.game.global_game import ENTER_SCENE_OK
from pwm.game.global_shop import SILVER_COIN
from pwm.protocol.global_wire import LOGIN_RESULT

LUCKY = 21
BAG = {
    "slots": 2,
    "items": {"7100": {"max_stack": 9999, "bound": False}, "6200": {"max_stack": 9999, "bound": True}},
}
CRAFT = {
    "starting_vigor": 20,
    "min_role_level": 17,
    "gather_level": 0,
    "cooking_level": 0,
    "lucky_level": 0,
    "source": {
        "scene_class": PUBLIC,
        "pos_id": 7,
        "index": 0,
        "position": list(START),
        "radius": 1,
        "item_id": 7100,
        "quantity": 10,
        "vigor": 10,
        "skill_level": 1,
    },
    "recipe": {
        "item_id": 6200,
        "quantity": 1,
        "material_id": 7100,
        "material_quantity": 5,
        "vigor": 5,
        "skill_level": 1,
    },
    "rank_up": {"starting_contribution": 1, "rows": {"21001": {"player_level": 17, "contribution": 1, "silver": 1000}}},
}


def test_lucky_star_charges_both_balances_and_restores_rank_over_tcp(tmp_path):
    """Reject unaffordable and replayed training, then advertise the saved rank."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "lucky-star.sqlite3"
    source, _, _, _ = trial_profiles()
    serve = partial(case.serve, source, craft=CRAFT, bag=BAG, starting_stats=fixture.LAB_STARTING_STATS)
    with serve() as (web, game), case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "LuckyLearner")
        case.read_scene(client, role)
        with web.transaction(write=True) as db:
            db.execute(text("UPDATE global_role_stats SET level = 17 WHERE character_id = :role"), {"role": role})
            save_wallet_balance(db, role, SILVER_COIN, 999)
        send(case, client, ENTER_SCENE_OK, ((1, 1),))
        assert not fields(send(case, client, LIFE_SKILL_LEVEL_UP, ((1, LUCKY),)), LIFE_SKILL_LEVEL_UP_RESULT)
        with web.transaction(write=True) as db:
            assert wallet_balance(db, role, SILVER_COIN, 0) == 999
            assert contribution_balance(db, role, 1) == 1
            save_wallet_balance(db, role, SILVER_COIN, 1000)
        result = send(case, client, LIFE_SKILL_LEVEL_UP, ((1, LUCKY),))
        assert fields(result, LIFE_SKILL_LEVEL_UP_RESULT) == [{1: LUCKY, 2: 1, 3: 0}]
        assert not fields(send(case, client, LIFE_SKILL_LEVEL_UP, ((1, LUCKY),)), LIFE_SKILL_LEVEL_UP_RESULT)
    with serve() as (web, game), case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
        case.take(client, LOGIN_RESULT)
        client.send(11271, integer(1, role))
        case.take(client, 12354)
        case.read_scene(client, role, level=17)
        packets = send(case, client, ENTER_SCENE_OK, ((1, 1),))
        assert fields(packets, LIFE_SKILL_LEVELS)[0][5] == 1
        with web.transaction() as db:
            assert wallet_balance(db, role, SILVER_COIN, 0) == 0
            assert contribution_balance(db, role, 1) == 0


def test_life_skill_guide_needs_the_paid_circle_and_persisted_lucky_rank(tmp_path):
    """Recognize a real earlier upgrade when the guide's level gate later opens."""
    from pwm.db import missions
    from pwm.game.global_missions import MISSION_COMMIT, MISSION_COMMIT_RESULT

    case = fixture.GlobalGameTest()
    case.database = tmp_path / "lucky-star-guide.sqlite3"
    source, _, _, _ = trial_profiles()
    circle, guide = 1969, 643
    quests = [
        {
            "mission_id": circle,
            "scene_class": PUBLIC,
            "prerequisite_id": None,
            "npc": {"data_id": source.npcs[0].data_id, "position": list(START), "radius": 0.3},
            "action": {"complete_on_accept": True},
        },
        {
            "mission_id": guide,
            "scene_class": PUBLIC,
            "prerequisite_id": circle,
            "npc": None,
            "action": {"life_skill_rank": {"skill_id": LUCKY, "rank": 1}},
            "access": {"min_level": 22},
            "silver": 11,
        },
    ]
    serve = partial(
        case.serve,
        source,
        quest=quests,
        craft=CRAFT,
        bag=BAG,
        starting_stats=fixture.LAB_STARTING_STATS,
    )
    with serve() as (web, game), case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "LifeSkillGuide")
        case.read_scene(client, role)
        with web.transaction(write=True) as db:
            db.execute(text("UPDATE global_role_stats SET level = 17 WHERE character_id = :role"), {"role": role})
            save_wallet_balance(db, role, SILVER_COIN, 1000)
        send(case, client, ENTER_SCENE_OK, ((1, 1),))
        assert fields(send(case, client, LIFE_SKILL_LEVEL_UP, ((1, LUCKY),)), LIFE_SKILL_LEVEL_UP_RESULT) == [
            {1: LUCKY, 2: 1, 3: 0}
        ]
        assert fields(send(case, client, MISSION_COMMIT, ((1, guide),)), MISSION_COMMIT_RESULT) == [{1: guide, 2: 0}]
        with web.transaction(write=True) as db:
            assert missions.mission_stage(db, role, guide) is None
            assert missions.accept(db, role, circle, missions.TURNED_IN, None)
            db.execute(text("UPDATE global_role_stats SET level = 22 WHERE character_id = :role"), {"role": role})
    with serve() as (web, game), case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
        case.take(client, LOGIN_RESULT)
        client.send(11271, integer(1, role))
        case.take(client, 12354)
        case.read_scene(client, role, level=22)
        send(case, client, ENTER_SCENE_OK, ((1, 1),))
        assert fields(send(case, client, MISSION_COMMIT, ((1, guide),)), MISSION_COMMIT_RESULT) == [{1: guide, 2: 1}]
        assert fields(send(case, client, MISSION_COMMIT, ((1, guide),)), MISSION_COMMIT_RESULT) == [{1: guide, 2: 0}]
        with web.transaction() as db:
            assert wallet_balance(db, role, SILVER_COIN, 0) == 11
