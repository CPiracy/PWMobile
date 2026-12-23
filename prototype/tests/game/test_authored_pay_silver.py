"""Exercise a fee objective using only fictional server currency."""

import pytest
import test_global_game as fixture
from acceptance_starts import wait_for
from loopback_client import integer

from pwm.db import missions as mission_store
from pwm.db.wallet import wallet_balance
from pwm.game.global_game import SILVER_COIN
from pwm.game.global_missions import MISSION_COMMIT_RESULT, parse_mission


def test_fee_is_charged_at_hand_in_only_and_survives_restart(tmp_path):
    """Require the predecessor and debit once after explicit submission."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "fee.db"
    scene = fixture.Scene(41, (0.0, 0.0, 0.0))
    quests = [
        dict(fixture.LAB_QUEST, mission_id=7101, action={"complete_on_accept": True}, experience=0, silver=10),
        dict(fixture.LAB_QUEST, mission_id=7102, prerequisite_id=7101, action={"pay_silver": 7}, experience=0),
    ]
    with case.serve(scene, quest=quests) as (web, game):
        role = game.create_role("local", "FeeRoute", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        first, second = game.missions[7101], game.missions[7102]
        initial = game.wallet_defaults[SILVER_COIN]
        assert game.change_mission("local", role, second, commit=False) is None
        assert game.change_mission("local", role, second, commit=True) is None
        assert game.change_mission("local", role, first, commit=False)
        assert game.change_mission("local", role, first, commit=True)
        assert game.change_mission("local", role, second, commit=False)
        with web.transaction() as db:
            assert wallet_balance(db, role, SILVER_COIN, initial) == initial + 10
            assert mission_store.mission_stage(db, role, 7102) == mission_store.ACCEPTED

    with case.serve(scene, quest=quests) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            case.read_scene(client, role, class_id=scene.class_id)
            client.send(10276, integer(1, 1))
            client.send(1)
            wait_for(client, 2)
            client.send(12895, integer(1, 7102))
            assert wait_for(client, MISSION_COMMIT_RESULT) == {1: 7102, 2: 1}
            client.send(12895, integer(1, 7102))
            assert wait_for(client, MISSION_COMMIT_RESULT) == {1: 7102, 2: 0}
            with web.transaction() as db:
                assert wallet_balance(db, role, SILVER_COIN, initial) == initial + 3
                assert mission_store.mission_stage(db, role, 7102) == mission_store.TURNED_IN

    with case.serve(scene, quest=quests) as (web, game):
        assert game.change_mission("local", role, game.missions[7102], commit=True) is None
        with web.transaction() as db:
            assert wallet_balance(db, role, SILVER_COIN, initial) == initial + 3


@pytest.mark.parametrize("reason", ["balance", "contact"])
def test_fee_refusal_preserves_active_mission_and_wallet(tmp_path, reason):
    """Reject an unaffordable fee or distant contact without changing state."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "fee-refusal.db"
    scene = fixture.Scene(41, (0.0, 0.0, 0.0))
    quest = dict(fixture.LAB_QUEST, mission_id=7102, action={"pay_silver": 7}, experience=0)
    if reason == "balance":
        quest["action"]["pay_silver"] = 1000000000
    else:
        quest["turn_in_npc"] = {"data_id": 602, "position": [3, 0, 0], "radius": 1}
    with case.serve(scene, quest=quest) as (web, game):
        role = game.create_role("local", "FeeBlocked", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        initial = game.wallet_defaults[SILVER_COIN]
        objective = game.missions[7102]
        assert game.change_mission("local", role, objective, commit=False)
        assert game.change_mission("local", role, objective, commit=True) is None
        with web.transaction() as db:
            assert wallet_balance(db, role, SILVER_COIN, initial) == initial
            assert mission_store.mission_stage(db, role, 7102) == mission_store.ACCEPTED


@pytest.mark.parametrize("fee, silver", [(0, 0), (False, 0), (-1, 0), (1, 1)])
def test_fee_rejects_invalid_cost_or_silver_reward(fee, silver):
    """Reject malformed fees and authoring a refund in the same objective."""
    with pytest.raises(ValueError):
        parse_mission(dict(fixture.LAB_QUEST, action={"pay_silver": fee}, silver=silver), None)


def test_fee_automatic_acceptance_does_not_debit_wallet(tmp_path):
    """Allow a verified predecessor to activate the fee without charging it."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "fee-auto.db"
    scene = fixture.Scene(41, (0.0, 0.0, 0.0))
    quests = [
        dict(
            fixture.LAB_QUEST,
            mission_id=7101,
            action={"complete_on_accept": True},
            experience=0,
            silver=10,
            auto_accept_next=7102,
        ),
        dict(
            fixture.LAB_QUEST,
            mission_id=7102,
            npc=None,
            turn_in_npc=fixture.LAB_QUEST["npc"],
            prerequisite_id=7101,
            action={"pay_silver": 7},
            experience=0,
        ),
    ]
    with case.serve(scene, quest=quests) as (web, game):
        role = game.create_role("local", "FeeAuto", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        first, second = game.missions[7101], game.missions[7102]
        assert game.change_mission("local", role, first, commit=False)
        assert game.change_mission("local", role, first, commit=True)
        with web.transaction() as db:
            assert wallet_balance(db, role, SILVER_COIN, 0) == 10
            assert mission_store.mission_stage(db, role, 7102) == mission_store.ACCEPTED
        assert game.change_mission("local", role, second, commit=True)
        with web.transaction() as db:
            assert wallet_balance(db, role, SILVER_COIN, 0) == 3


def test_fee_wallet_write_failure_rolls_back_stage_and_rewards(tmp_path):
    """Allow retry after a failed atomic currency write without duplicating any reward."""
    from contextlib import closing

    from pwm.db.errors import Error
    from pwm.db.wallet import save_wallet_balance

    case = fixture.GlobalGameTest()
    case.database = tmp_path / "fee-rollback.db"
    scene = fixture.Scene(41, (0.0, 0.0, 0.0))
    quest = dict(
        fixture.LAB_QUEST,
        mission_id=7101,
        action={"pay_silver": 7},
        experience=3,
        items=[{"item_id": 6000, "quantity": 1}],
        can_abandon=True,
    )
    with case.serve(scene, quest=quest, bag=fixture.HEALING_BAG, starting_stats=fixture.LAB_STARTING_STATS) as (
        web,
        game,
    ):
        role = game.create_role("local", "FeeRetry", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        objective = game.missions[7101]
        with web.transaction(write=True) as db:
            save_wallet_balance(db, role, SILVER_COIN, 10)
        assert game.change_mission("local", role, objective, commit=False)
        with closing(web.connect()) as db, db:
            db.execute("CREATE TRIGGER reject_fee BEFORE UPDATE ON global_wallet BEGIN SELECT RAISE(FAIL, 'test'); END")
        with pytest.raises(Error):
            game.change_mission("local", role, objective, commit=True)
        assert game.role("local", role)["experience"] == 0
        with web.transaction() as db:
            assert wallet_balance(db, role, SILVER_COIN, 0) == 10
            assert mission_store.mission_stage(db, role, 7101) == mission_store.ACCEPTED
        with closing(web.connect()) as db, db:
            assert list(db.execute("SELECT item_id FROM global_bag WHERE character_id = ?", (role,))) == []
            db.execute("DROP TRIGGER reject_fee")
        with web.transaction(write=True) as db:
            assert objective.abandon(db, "local", role)
        assert game.change_mission("local", role, objective, commit=False)
        assert game.change_mission("local", role, objective, commit=True)
        assert game.role("local", role)["experience"] == 3
        with web.transaction() as db:
            assert wallet_balance(db, role, SILVER_COIN, 0) == 3
