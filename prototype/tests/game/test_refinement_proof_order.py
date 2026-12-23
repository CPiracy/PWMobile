"""Preserve a workshop lesson's exact earned item across ordinary upgrade orderings."""

from contextlib import closing
from functools import partial

import pytest
import test_global_game as fixture
import test_mission_refinement as refinement

from pwm.db import missions as mission_store
from pwm.game.global_missions import ACCEPTED, COMPLETED, TURNED_IN, mission_stage

LESSON = refinement.QUEST
GRANT, STEP, SUCCESSOR = LESSON - 1, LESSON + 1, LESSON + 2


def profiles(max_rank, gate_rank):
    """Build a profession grant, a paying lesson and its later rank requirement.

    Args:
        max_rank: Last available upgrade.
        gate_rank: Successor's minimum earned rank.

    Returns:
        Inventory and mission test profiles.
    """
    grant = refinement.MISSION | {
        "mission_id": GRANT,
        "action": {"complete_on_accept": True},
        "items": [{"item_id": refinement.MATERIAL, "quantity": max_rank}],
        "profession_items": {str(job): refinement.FIRST for job in range(15)},
    }
    lesson = refinement.MISSION | {"prerequisite_id": GRANT}
    successor = refinement.MISSION | {
        "mission_id": SUCCESSOR,
        "prerequisite_id": LESSON,
        "action": {"complete_on_accept": True},
        "refinement_prerequisite": {"client_mission_id": STEP, "grant_mission_id": GRANT, "level": gate_rank},
    }
    bag = refinement.BAG | {
        "refinement": refinement.RULE | {"ladder": [{"material_quantity": 1, "min_level": 1}] * (max_rank - 1)}
    }
    return bag, [grant, lesson, successor]


def issue_weapon(case, web, game):
    """Claim the profession reward after obtaining a second, identical weapon.

    Args:
        case: Workshop test fixture.
        web: Test world with isolated storage.
        game: Game server handling the lesson.

    Returns:
        Role ID, granted and older GUIDs, and an authenticated request function.
    """
    role, _, send, guids = case.prepare(web, game, materials=4)
    assert game.change_mission("local", role, game.missions[GRANT], commit=False)
    assert game.change_mission("local", role, game.missions[GRANT], commit=True)
    old = guids[refinement.FIRST]
    items = send("GET", f"/characters/{role}/inventory")[1]["items"]
    (issued,) = [item["guid"] for item in items if item["item_id"] == refinement.FIRST and item["guid"] != old]
    assert game.change_mission("local", role, game.missions[LESSON], commit=False)
    return role, issued, old, send


def increase(send, role, guid, rank):
    """Apply a normal improvement and verify its saved rank.

    Args:
        send: Character request function.
        role: Character being tested.
        guid: Selected weapon instance.
        rank: Expected resulting rank.
    """
    result = send("POST", f"/characters/{role}/refinement/{guid}", body={})
    assert result[0] == 200 and result[1]["level"] == rank


def proof_state(web, role, guid):
    """Read the actual rank together with the lesson receipt.

    Args:
        web: Test world with isolated storage.
        role: Character being tested.
        guid: Upgraded item instance.

    Returns:
        Current rank and the stored stage, weapon and verified rank.
    """
    with closing(web.connect()) as database:
        rank = database.execute("SELECT level FROM lab_item_refinements WHERE guid = ?", (guid,)).fetchone()
        receipt = database.execute(
            "SELECT stage, refined_item_guid, verified_refinement_rank FROM global_missions "
            "WHERE character_id = ? AND mission_id = ?",
            (role, LESSON),
        ).fetchone()
        return (rank[0] if rank else 0), tuple(receipt)


def reconnect(case, web):
    """Reconnect after restarting the world.

    Args:
        case: Workshop test fixture.
        web: Restarted test world.

    Returns:
        An authenticated request function for the same account.
    """
    token, _ = case.ticket(web, fixture.TEST_KEY)
    return partial(fixture.request, web.server_port, token=token)


@pytest.mark.parametrize(("rank", "gate_rank"), [(2, 2), (3, 2), (3, 3), (4, 2)])
def test_consecutive_refinement_before_lesson_turn_in_preserves_proof(tmp_path, rank, gate_rank):
    """Further improvements before claiming +1 must not block the valid higher gate after restart.

    Args:
        tmp_path: Directory for the persistent test database.
        rank: Rank to reach before the final admission check.
        gate_rank: Minimum rank for admission.
    """
    case = refinement.MissionRefinementTest()
    case.database = tmp_path / "workshop.sqlite3"
    bag, missions = profiles(rank, gate_rank)
    with case.start(bag=bag, mission=missions) as (web, game):
        role, issued, _, send = issue_weapon(case, web, game)
        increase(send, role, issued, 1)
        assert proof_state(web, role, issued) == (1, (COMPLETED, issued, 1))
    with case.start(bag=bag, mission=missions) as (web, game):
        send = reconnect(case, web)
        for level in range(2, rank + 1):
            increase(send, role, issued, level)
        assert proof_state(web, role, issued) == (rank, (COMPLETED, issued, rank))
    with case.start(bag=bag, mission=missions) as (web, game):
        assert proof_state(web, role, issued) == (rank, (COMPLETED, issued, rank))
        assert game.change_mission("local", role, game.missions[LESSON], commit=True)
        assert not game.change_mission("local", role, game.missions[LESSON], commit=True)
    with case.start(bag=bag, mission=missions) as (web, game):
        with web.transaction() as database:
            assert mission_store.refinement_proof(database, role, GRANT, LESSON) == (issued, rank)
        assert game.change_mission("local", role, game.missions[SUCCESSOR], commit=False)
        assert game.change_mission("local", role, game.missions[SUCCESSOR], commit=True)
        assert not game.change_mission("local", role, game.missions[SUCCESSOR], commit=True)
        with web.transaction() as database:
            assert mission_stage(database, role, SUCCESSOR) == TURNED_IN


def test_same_item_id_wrong_guid_does_not_consume_the_lesson(tmp_path):
    """An ordinary upgrade of another eligible weapon must not claim the exact issued-item objective.

    Args:
        tmp_path: Directory for the persistent test database.
    """
    case = refinement.MissionRefinementTest()
    case.database = tmp_path / "identity.sqlite3"
    bag, missions = profiles(2, 2)
    with case.start(bag=bag, mission=missions) as (web, game):
        role, issued, other, send = issue_weapon(case, web, game)
        assert issued != other
        increase(send, role, other, 1)
        assert proof_state(web, role, other) == (1, (ACCEPTED, None, None))
        assert not game.change_mission("local", role, game.missions[LESSON], commit=True)
    with case.start(bag=bag, mission=missions) as (web, game):
        send = reconnect(case, web)
        increase(send, role, issued, 1)
        assert proof_state(web, role, issued) == (1, (COMPLETED, issued, 1))
        assert game.change_mission("local", role, game.missions[LESSON], commit=True)
    with case.start(bag=bag, mission=missions) as (web, game):
        send = reconnect(case, web)
        increase(send, role, issued, 2)
        assert proof_state(web, role, issued) == (2, (TURNED_IN, issued, 2))
        assert game.change_mission("local", role, game.missions[SUCCESSOR], commit=False)
        assert game.change_mission("local", role, game.missions[SUCCESSOR], commit=True)


@pytest.mark.parametrize(("rank", "gate_rank"), [(3, 2), (3, 3), (4, 2), (4, 4)])
def test_consecutive_refinement_after_lesson_turn_in_satisfies_threshold(tmp_path, rank, gate_rank):
    """Keep higher ranks valid for a lower or matching gate after the original lesson was claimed.

    Args:
        tmp_path: Directory for the persistent test database.
        rank: Rank to reach before the final admission check.
        gate_rank: Minimum rank for admission.
    """
    case = refinement.MissionRefinementTest()
    case.database = tmp_path / "rank-threshold.sqlite3"
    bag, missions = profiles(rank, gate_rank)
    with case.start(bag=bag, mission=missions) as (web, game):
        role, issued, _, send = issue_weapon(case, web, game)
        increase(send, role, issued, 1)
        assert game.change_mission("local", role, game.missions[LESSON], commit=True)
    with case.start(bag=bag, mission=missions) as (web, game):
        send = reconnect(case, web)
        for level in range(2, rank + 1):
            increase(send, role, issued, level)
        assert proof_state(web, role, issued) == (rank, (TURNED_IN, issued, rank))
    with case.start(bag=bag, mission=missions) as (web, game):
        with web.transaction() as database:
            assert mission_store.refinement_proof(database, role, GRANT, LESSON) == (issued, rank)
        assert game.change_mission("local", role, game.missions[SUCCESSOR], commit=False)
