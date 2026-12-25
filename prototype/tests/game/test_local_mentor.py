"""Exercise the opt-in mentor board with owned roles and a real personal battle."""

from functools import partial

import test_global_game as fixture
import test_personal_open_defeats as personal
from protocol.fixture_fields import integer
from test_personal_open_defeats import ACTORS, COMBAT, OTHER, POINT, QUESTS, SCENE_PROFILE

from pwm.config.models import Settings
from pwm.db import missions as mission_store
from pwm.db.wallet import wallet_balance
from pwm.game.global_missions import MISSION_COMMIT
from pwm.game.global_shop import SILVER_COIN

ACCOUNTS = fixture.ACCOUNTS | {"third": "third-account-local-mentor-pilot-key"}


def open_session(world, account):
    status, payload = fixture.request(world.server_port, "POST", "/session", ACCOUNTS[account])
    assert status == 201
    return payload["token"]


def create(game, account):
    attributes = {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}
    return game.create_role(account, account.title() + "Player", attributes, [42, 131])["id"]


def board(world, token, role, action=None, **fields):
    route = f"/characters/{role}/mentor"
    if action is None:
        return fixture.request(world.server_port, "GET", route, token)
    return fixture.request(world.server_port, "POST", route, token, {"action": action, **fields})


def test_mentor_board_is_disabled_by_default(tmp_path):
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "disabled.sqlite3"
    with case.serve() as (world, game):
        role = create(game, "local")
        assert board(world, open_session(world, "local"), role)[0] == 404


def test_mentor_consent_and_offers_bind_both_roles_and_survive_restart(tmp_path):
    case = personal.PersonalDefeatTest()
    case.database = tmp_path / "mentor.sqlite3"
    settings = Settings.model_validate({"game": {"mentor": {"mentor_min_level": 1, "missions": [OTHER]}}})
    missions = [quest | {"can_abandon": False} if quest["mission_id"] == OTHER else quest for quest in QUESTS]
    options = dict(
        settings=settings,
        quest=missions,
        combat=COMBAT,
        accounts=ACCOUNTS,
        starting_stats=fixture.LAB_STARTING_STATS,
        game_factory=partial(fixture.GlobalGameServer, scene_players=True),
    )
    with case.serve(SCENE_PROFILE, **options) as (world, game):
        mentor, apprentice, outsider = [create(game, account) for account in ACCOUNTS]
        owner, student, third = [open_session(world, account) for account in ACCOUNTS]
        quest = game.missions[OTHER]
        assert game.change_mission("second", apprentice, quest, commit=False) is None
        assert board(world, third, mentor)[0] == 404
        assert board(world, owner, mentor, "invite", apprentice_id=mentor, request_key="self")[0] == 409

        status, created = board(world, owner, mentor, "invite", apprentice_id=apprentice, request_key="first")
        assert status == 200
        first = created["relationships"][0]["id"]
        assert board(world, owner, mentor, "consent", relationship_id=first)[0] == 409
        assert board(world, third, outsider, "consent", relationship_id=first)[0] == 409
        assert board(world, owner, mentor, "close", relationship_id=first)[0] == 200
        assert board(world, student, apprentice, "consent", relationship_id=first)[0] == 409
        assert board(world, owner, mentor, "invite", apprentice_id=apprentice, request_key="first")[0] == 409

        status, created = board(world, owner, mentor, "invite", apprentice_id=apprentice, request_key="second")
        assert status == 200
        second = created["relationships"][0]["id"]
        assert first != second
        assert board(world, student, apprentice, "consent", relationship_id=second)[0] == 200
        assert board(world, student, apprentice, "consent", relationship_id=second)[0] == 409
        assert (
            board(world, student, apprentice, "offer", relationship_id=second, mission_id=OTHER, request_key="foreign")[
                0
            ]
            == 409
        )
        status, offered = board(
            world, owner, mentor, "offer", relationship_id=second, mission_id=OTHER, request_key="first-offer"
        )
        assert status == 200
        stale = offered["offers"][0]["id"]
        assert board(world, owner, mentor, "close", relationship_id=second)[0] == 200
        assert board(world, student, apprentice, "enroll", offer_id=stale)[0] == 409

        status, created = board(world, owner, mentor, "invite", apprentice_id=apprentice, request_key="third")
        assert status == 200
        active = created["relationships"][0]["id"]
        assert board(world, student, apprentice, "consent", relationship_id=active)[0] == 200
        assert (
            board(world, owner, mentor, "offer", relationship_id=active, mission_id=OTHER, request_key="first-offer")[0]
            == 409
        )
        status, offered = board(
            world, owner, mentor, "offer", relationship_id=active, mission_id=OTHER, request_key="next-offer"
        )
        assert status == 200
        offer = offered["offers"][0]["id"]
        assert board(world, third, outsider, "enroll", offer_id=offer)[0] == 409
        assert board(world, student, apprentice, "enroll", offer_id=stale)[0] == 409
        game.save_position("second", apprentice, (5, 0, 0), scene=SCENE_PROFILE)
        assert board(world, student, apprentice, "enroll", offer_id=offer)[0] == 409
        assert board(world, student, apprentice)[1]["offers"][0]["status"] == "offered"

    with case.serve(SCENE_PROFILE, **options) as (world, game):
        student, ticket = case.ticket(world, ACCOUNTS["second"])
        game.save_position("second", apprentice, POINT, scene=SCENE_PROFILE)
        with world.transaction() as connection:
            previous = wallet_balance(connection, apprentice, SILVER_COIN, game.wallet_defaults.get(SILVER_COIN, 0))
        with case.connect(game, ticket) as client:
            assert sum(number == 10870 for number, _ in case.select(client, apprentice)) == 1
            assert board(world, student, apprentice, "enroll", offer_id=offer)[0] == 200
            assert sum(number == 10870 for number, _ in case.replies(client)) == 1
            assert board(world, student, apprentice, "enroll", offer_id=offer)[0] == 409
            assert board(world, student, apprentice, "close", relationship_id=active)[0] == 200
            assert game.attack("third", outsider, SCENE_PROFILE, 42001, ACTORS[2]) is None
            client.send(12890, integer(1, 42001) + integer(2, ACTORS[2]))
            case.replies(client)
            assert case.state(game, apprentice)[OTHER] == (mission_store.COMPLETED, 1)
            client.send(12890, integer(1, 42001) + integer(2, ACTORS[2]))
            case.replies(client)
            assert case.state(game, apprentice)[OTHER] == (mission_store.COMPLETED, 1)
            client.send(MISSION_COMMIT, integer(1, OTHER))
            assert case.take(client, 12550)[2] == 1
            case.replies(client)
            client.send(MISSION_COMMIT, integer(1, OTHER))
            assert case.take(client, 12550)[2] == 0
        with world.transaction() as connection:
            assert mission_store.mission_stage(connection, apprentice, OTHER) == mission_store.TURNED_IN
            assert wallet_balance(connection, apprentice, SILVER_COIN, 0) == previous + game.missions[OTHER].silver
