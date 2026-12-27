"""Keep a v6 refinement save intact while installing the new admission proof schema."""

import sqlite3
from contextlib import closing
from functools import partial

import test_global_game as fixture
import test_mission_refinement as refinement

from pwm.game.global_missions import TURNED_IN, mission_stage

LEGACY_COLUMNS = (
    "character_id",
    "mission_id",
    "stage",
    "loot_count",
    "copy_event",
    "dialogue_visit",
    "timer_deadline",
    "copy_result_until",
    "copy_deadline",
    "arrival_scene",
    "arrival_origin",
    "selected_successor",
)
MIGRATED_COLUMNS = (
    "arrival_acknowledged",
    "selected_option",
    "selected_deltas",
    "reward_item_guid",
    "refined_item_guid",
    "verified_refinement_rank",
    "rating_target",
)


def test_upgrade_preserves_completed_legacy_refinement_without_inventing_proof(tmp_path):
    """Reopen the old progress schema with a completed lesson and an existing rank.

    Args:
        tmp_path: Isolated synthetic database directory.
    """
    case = refinement.MissionRefinementTest()
    case.database = tmp_path / "v6.sqlite3"
    lesson_id = refinement.QUEST
    grant_id, step_id, next_id = lesson_id - 1, lesson_id + 1, lesson_id + 2
    grant = refinement.MISSION | {
        "mission_id": grant_id,
        "action": {"complete_on_accept": True},
        "items": [{"item_id": refinement.MATERIAL, "quantity": 1}],
        "profession_items": {str(profession): refinement.FIRST for profession in range(15)},
    }
    lesson = refinement.MISSION | {"prerequisite_id": grant_id}
    successor = refinement.MISSION | {
        "mission_id": next_id,
        "prerequisite_id": lesson_id,
        "action": {"complete_on_accept": True},
        "refinement_prerequisite": {"client_mission_id": step_id, "grant_mission_id": grant_id, "level": 2},
    }
    # Generate genuine completed rewards and an existing item rank before restoring the v6 table shape.
    with case.start(mission=[grant, lesson]) as (web, game):
        role, _, send, guids = case.prepare(web, game, materials=1)
        assert game.change_mission("local", role, game.missions[grant_id], commit=False)
        assert game.change_mission("local", role, game.missions[grant_id], commit=True)
        items = send("GET", f"/characters/{role}/inventory")[1]["items"]
        (issued,) = [
            item["guid"]
            for item in items
            if item["item_id"] == refinement.FIRST and item["guid"] != guids[refinement.FIRST]
        ]
        assert game.change_mission("local", role, game.missions[lesson_id], commit=False)
        assert send("POST", f"/characters/{role}/refinement/{issued}", body={})[1]["level"] == 1
        assert game.change_mission("local", role, game.missions[lesson_id], commit=True)
        assert case.stage(web, role) == TURNED_IN

    with closing(sqlite3.connect(case.database)) as database, database:
        for column in MIGRATED_COLUMNS:
            database.execute(f"ALTER TABLE global_missions DROP COLUMN {column}")
        assert tuple(row[1] for row in database.execute("PRAGMA table_info(global_missions)")) == LEGACY_COLUMNS
        old_progress = database.execute("SELECT * FROM global_missions ORDER BY character_id, mission_id").fetchall()
        old_rank = database.execute("SELECT level FROM lab_item_refinements WHERE guid = ?", (issued,)).fetchone()
        assert old_rank == (1,)
        assert [row[2] for row in old_progress] == [TURNED_IN, TURNED_IN]

    # Ordinary startup migrates the old schema; no progress or item rank is guessed from it.
    bag = refinement.BAG | {"refinement": refinement.RULE | {"ladder": [{"material_quantity": 1, "min_level": 1}]}}
    missions = [grant, lesson, successor]
    with case.start(bag=bag, mission=missions) as (web, game):
        with closing(web.connect()) as database:
            columns = LEGACY_COLUMNS + MIGRATED_COLUMNS
            assert {row[1] for row in database.execute("PRAGMA table_info(global_missions)")} == set(columns)
            rows = database.execute(
                f"SELECT {', '.join(columns)} FROM global_missions ORDER BY character_id, mission_id"
            ).fetchall()
            assert [tuple(row[: len(LEGACY_COLUMNS)]) for row in rows] == old_progress
            assert all(tuple(row[len(LEGACY_COLUMNS) :]) == (None,) * len(MIGRATED_COLUMNS) for row in rows)
            assert (
                database.execute("SELECT level FROM lab_item_refinements WHERE guid = ?", (issued,)).fetchone()[0] == 1
            )
        assert not game.change_mission("local", role, game.missions[next_id], commit=False)
        token, _ = case.ticket(web, fixture.TEST_KEY)
        send = partial(fixture.request, web.server_port, token=token)
        # A later real upgrade cannot reconstruct the missing historical award/lesson GUID.
        assert send("POST", f"/characters/{role}/refinement/{issued}", body={})[1]["level"] == 2
        assert not game.change_mission("local", role, game.missions[next_id], commit=False)
        with closing(web.connect()) as database:
            assert mission_stage(database, role, grant_id) == TURNED_IN
            assert mission_stage(database, role, lesson_id) == TURNED_IN
            assert mission_stage(database, role, step_id) is None
            assert mission_stage(database, role, next_id) is None

    # A second ordinary startup must be idempotent and preserve the legitimately upgraded item.
    with case.start(bag=bag, mission=missions) as (web, game):
        with closing(web.connect()) as database:
            assert (
                database.execute("SELECT level FROM lab_item_refinements WHERE guid = ?", (issued,)).fetchone()[0] == 2
            )
            assert database.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert database.execute("PRAGMA foreign_key_check").fetchall() == []
            assert mission_stage(database, role, next_id) is None
        assert not game.change_mission("local", role, game.missions[next_id], commit=False)
