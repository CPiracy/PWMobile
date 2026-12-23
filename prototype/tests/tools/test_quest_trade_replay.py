"""Replay four daily rotations on a synthetic, physically connected public route."""

import json
import struct
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, timedelta

from quest_trade_replay import run_trade_trials, serve
from test_compile_quest_trade_plan import inputs as inputs
from test_quest_trade_routes import world

from pwm.config.mission_trade_cycle import TradeCycle
from pwm.game.global_game import Scene, SceneNpc
from pwm.game.navigation import PoleGrid

POINTS = [(i + 1.25, 2.5, 0.25) for i in range(10)]
SPAWN = (0.25, 2.5, 0.25)


def trial_inputs(*, gap=False):
    """Build independent synthetic contacts and an optional impassable ground gap.

    Args:
        gap: Whether to interrupt the only route between the first two merchants.

    Returns:
        Validated four-rotation cycle and mapping of its synthetic public scene.
    """
    contacts = [dict(scene_id=4, npc_id=500 + i, position=list(point), radius=0.25) for i, point in enumerate(POINTS)]
    variants = []
    for root in (31, 51, 71, 91):
        steps = []
        for i in range(10):
            steps.append(
                dict(
                    mission_id=root + i,
                    logic_id=100 + i,
                    limit_id=root + i,
                    predecessor_mission_id=None if i == 0 else root + i - 1,
                    next_mission_id=None if i == 9 else root + i + 1,
                    giver=contacts[i],
                    recipient=contacts[(i + 1) % 10],
                    accept_group=1,
                    report_group=2,
                    option_group=3,
                    accept_lines=[1],
                    report_lines=[2],
                    option_lines=[3],
                    debit={"item_id": 501 + i, "quantity": 1},
                    grant=None if i == 9 else {"item_id": 502 + i, "quantity": 1},
                    payout_name="synthetic",
                    experience=i + 1,
                    silver=2 * (i + 1),
                    route_status="in_scene_unverified",
                )
            )
        variants.append(
            dict(
                root_mission_id=root,
                start_grant=steps[0]["debit"],
                start_cost_silver=0,
                steps=steps,
                total_experience=55,
                total_silver=110,
            )
        )
    cycle = TradeCycle.model_validate(
        dict(
            statistics_id=72,
            activity=dict(
                source="reviewed_activity_reference",
                activity_id=2,
                activity_type=1,
                entry_rule_id=2,
                unlock_function_id=3,
                minimum_level=5,
                solo=True,
            ),
            policy=dict(
                epoch_utc=date(2026, 1, 1),
                variant_selection="daily_rotation",
                max_daily_starts=1,
                max_active_chains=1,
                initial_token="grant_on_accept",
                token_order="reviewed_catalog_candidates",
                final_token="consume",
                start_cost_silver=0,
                payout="balance_nominal",
            ),
            variants=variants,
        )
    )
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 12.0, 0.5, 10.0, 24, 1)
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    terrain = cell * 3 + struct.pack("<IBB", 0, 0, 0) + cell * 20 if gap else cell * 24
    scene = Scene(
        4,
        list(SPAWN),
        ground=PoleGrid(header + terrain),
        require_ground_contact=True,
        npcs=tuple(SceneNpc(600 + i, 500 + i, point, 1, 1) for i, point in enumerate(POINTS)),
    )
    return cycle, {4: scene}


def no_depart(*args):
    """Reject any transportation request on an entirely local test circuit.

    Args:
        *args: Unexpected travel callback arguments.

    Raises:
        AssertionError: A local circuit requested a departure.
    """
    raise AssertionError("local circuit requested a departure")


def test_replays_four_rotations_and_restarts(tmp_path):
    """Verify actual rewards and persistence through all four daily rotations.

    Args:
        tmp_path: Isolated directory for the four synthetic SQLite worlds.
    """
    cycle, scenes = trial_inputs()
    report = run_trade_trials(cycle, scenes, frozenset(), tmp_path, depart=no_depart)
    assert json.loads(json.dumps(report)) == report
    assert report["fixture_level"] == 5
    assert report["completed_roots"] == [31, 51, 71, 91]
    assert report["blocked_roots"] == []
    assert report["summary"] == {"rotations": 4, "persisted_steps": 40, "verified_steps": 40}
    for row in report["variants"]:
        assert row["status"] == "completed" and row["restarted"]
        assert row["spawn"] == list(SPAWN) and row["steps_completed"] == 10
        assert row["experience"] == 55 and row["silver"] == 110
        assert row["steps"][0]["start"] == list(POINTS[0])
        assert all(
            previous["endpoint"] == following["start"] for previous, following in zip(row["steps"], row["steps"][1:])
        )
        assert row["completed_steps"] == [row["root_mission_id"] + i for i in range(10)]


def test_impassable_leg_never_pays(tmp_path):
    """Verify that an impassable ground route cannot grant the first payout.

    Args:
        tmp_path: Isolated directory for the blocked-route trial worlds.
    """
    cycle, scenes = trial_inputs(gap=True)
    report = run_trade_trials(cycle, scenes, frozenset(), tmp_path, depart=no_depart)
    assert report["completed_roots"] == [] and report["blocked_roots"] == [31, 51, 71, 91]
    assert report["summary"] == {"rotations": 4, "persisted_steps": 0, "verified_steps": 0}
    assert all(
        row["status"] == "blocked" and row["steps_completed"] == 0 and row["experience"] == row["silver"] == 0
        for row in report["variants"]
    )


def test_swim_only_leg_never_pays(tmp_path, inputs):
    """Reject valid swimming movement as evidence of a dry courier route.

    Args:
        tmp_path: Separate databases for each daily rotation.
        inputs: Authored route and merchant fixture.
    """
    plan, scenes = world(inputs, water=True)
    cycle = TradeCycle.model_validate(plan.model_dump(include=set(TradeCycle.model_fields)))
    report = run_trade_trials(cycle, scenes, frozenset(), tmp_path, depart=no_depart)
    assert report["completed_roots"] == []
    assert report["blocked_roots"] == [31, 51, 71, 91]
    assert report["summary"] == {"rotations": 4, "persisted_steps": 0, "verified_steps": 0}


def test_authored_local_stops_require_real_transport_and_ack(tmp_path):
    """Verify actual transport to the approved stops bridging the synthetic gap.

    Args:
        tmp_path: Isolated directory for the local-stop trial worlds.
    """
    from pwm.game.mission_trade_travel import depart

    cycle, scenes = trial_inputs(gap=True)
    stops = {(500, 501): (2.75, 2.5, 0.25), (509, 500): SPAWN}
    report = run_trade_trials(cycle, scenes, frozenset(), tmp_path, depart=depart, stops=stops)
    assert report["completed_roots"] == [31, 51, 71, 91]
    for variant in report["variants"]:
        steps = variant["steps"]
        assert [step["test_stop"] for step in steps if step["departed"]] == [list(stops[(500, 501)]), list(SPAWN)]
        assert steps[0]["arrival_acknowledged"] and steps[-1]["arrival_acknowledged"]
        assert steps[0]["walk_start"] == list(stops[(500, 501)]) and steps[0]["walk_steps"] > 0
        assert steps[-1]["walk_start"] == list(SPAWN) and steps[-1]["walk_steps"] > 0


def test_trial_refuses_existing_database(tmp_path):
    """Keep earlier evidence intact when trial names collide.

    Args:
        tmp_path: Isolated directory for a pre-existing SQLite path.
    """
    import pytest

    cycle, scenes = trial_inputs()
    existing = tmp_path / "trade-71.sqlite3"
    existing.write_bytes(b"earlier trial")
    with pytest.raises(FileExistsError):
        run_trade_trials(cycle, scenes, frozenset(), tmp_path, depart=no_depart)
    assert list(tmp_path.iterdir()) == [existing]
    assert existing.read_bytes() == b"earlier trial"


def test_trial_status_never_reports_completion_after_a_close_failure(tmp_path):
    """Retain verified payments and mark a failed finalization as blocked.

    Args:
        tmp_path: Separate databases for each daily rotation.
    """
    cycle, scenes = trial_inputs()

    @contextmanager
    def fail_restart_close(path, plan, cities, primary, day):
        """Simulate a finalization error after the first rotation's restart.

        Args:
            path: Rotation database.
            plan: Merchant cycle.
            cities: Public city registry.
            primary: Starting city.
            day: Simulated UTC day.

        Yields:
            Running trade office.

        Raises:
            ValueError: The first rotation closes its restarted server.
        """
        with serve(path, plan, cities, primary, day) as office:
            yield office
        if path.name == "trade-31.sqlite3" and day == cycle.policy.epoch_utc + timedelta(days=1):
            raise ValueError("could not finalize replay")

    report = run_trade_trials(cycle, scenes, frozenset(), tmp_path, depart=no_depart, open_world=fail_restart_close)
    assert report["completed_roots"] == [51, 71, 91]
    assert report["blocked_roots"] == [31]
    assert report["variants"][0]["reason"] == "could not finalize replay"
    assert report["summary"] == {"rotations": 4, "persisted_steps": 40, "verified_steps": 40}


def test_profile_uses_a_separate_birth_scene_only_before_the_first_leg(tmp_path):
    """Move the level fixture to the source once and resume at the earned endpoint.

    Args:
        tmp_path: Isolated directory for the four synthetic SQLite worlds.
    """
    cycle, scenes = trial_inputs()
    scenes[11] = replace(scenes[4], class_id=11, npcs=())

    def alternate_birth(path, plan, cities, primary, day):
        """Create a fresh world where the courier was born in another city.

        Args:
            path: Per-rotation database.
            plan: Validated exchange schedule.
            cities: Both available cities.
            primary: Expected travel start.
            day: Current trial day.

        Returns:
            Isolated server context for the same database.
        """
        assert primary == 4
        return serve(path, plan, cities, 11, day)

    report = run_trade_trials(cycle, scenes, frozenset(), tmp_path, depart=no_depart, open_world=alternate_birth)
    assert report["completed_roots"] == [31, 51, 71, 91]
    for row in report["variants"]:
        assert row["created_in"] == 11 and row["fixture_scene"] == 4 and row["restarted"]
        assert row["steps"][1]["start"] == row["steps"][0]["endpoint"]
