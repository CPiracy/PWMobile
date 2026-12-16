"""Check terrain evidence used to reach starting quests and vendors."""

import json
import struct
from pathlib import Path

import pytest
from audit_loot import _walk_positions, _walk_to, report

from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_inventory import BagItem, BagProfile
from pwm.game.navigation import PoleGrid


@pytest.fixture
def courtyard():
    """Build a courtyard split by a wall with a single gap at the far end."""
    header = struct.pack("<4sI4fii", b"POLE", 2, 1, 5, 3, 10, 5, 3)
    land = struct.pack("<IBBHH", 0, 1, 0, 200, 150)
    void = struct.pack("<IBB", 0, 0, 0)
    grid = PoleGrid(header + land * 6 + void * 2 + land * 7)
    vendor = SceneNpc(6001, 612, (4.5, 2, 0.5), 1, 2)
    return Scene(41, (0.5, 2, 0.5), ground=grid, require_ground_contact=True, npcs=(vendor,))


def test_audit_purchases_only_after_walking_around_the_wall(courtyard, tmp_path: Path):
    """Reuse the path accepted by the server before checking the vendor radius."""
    shop = {
        "shop_id": 91,
        "scene_class": 41,
        "npc_data_id": 612,
        "radius": 1,
        "starting_balances": {"0": 7},
        "offers": {"62": {"item_id": 4, "buy_currency": 0, "buy_price": 7, "sell_currency": 0, "sell_price": 1}},
    }
    manifest = {"catalog": {"4": "Ore"}, "profession": 1, "available_shops": [91]}
    settings = {"start_scene": courtyard, "bag": BagProfile(1, {4: BagItem(1, True)}), "shop": shop}
    output = tmp_path / "report.json"
    assert report({"targets": []}, manifest, output, **settings) == 1
    assert "out of reach" in json.loads(output.read_text())[0]["reason"]
    manifest["walk_waypoints"] = [{"position": [4.5, 2, 0.5], "radius": 1}]
    path = _walk_positions(courtyard, manifest)
    assert (2.5, 2, 2.5) in path
    assert all(courtyard.accepts_move(a, b) for a, b in zip(path, path[1:]))
    assert report({"targets": []}, manifest, output, **settings) == 0
    assert json.loads(output.read_text())[0]["status"] == "reachable"
    manifest["walk_waypoints"].append({"position": list(courtyard.spawn), "radius": 0})
    returned = _walk_positions(courtyard, manifest)
    assert returned[: len(path)] == path
    assert returned[-1] == courtyard.spawn
    assert all(courtyard.accepts_move(a, b) for a, b in zip(returned, returned[1:]))


@pytest.mark.parametrize(
    "position, radius", [([0, 2], 1), ([0, 2, 0], -1), ([0, 2, 0], True), ([0, 2, 0], float("inf"))]
)
def test_invalid_waypoints_stop_the_audit(courtyard, position, radius):
    """Reject malformed waypoints instead of mistaking them for evidence."""
    with pytest.raises(ValueError, match="waypoint"):
        _walk_positions(courtyard, {"walk_waypoints": [{"position": position, "radius": radius}]})


def test_a_missing_surface_cannot_be_claimed_as_a_destination(courtyard):
    """Do not bridge the empty cell or skip an unreachable intermediate waypoint."""
    goals = [{"position": [2.5, 2, 0.5], "radius": 0.1}, {"position": [4.5, 2, 0.5], "radius": 1}]
    with pytest.raises(ValueError, match="route"):
        _walk_positions(courtyard, {"walk_waypoints": goals})


def test_precise_waypoint_within_one_cell(courtyard):
    """Allow an interaction that requires standing away from the cell centre."""
    target = (0.25, 2, 0.75)
    assert _walk_to(courtyard, courtyard.spawn, target, 0) == [target]


def test_short_budget_is_not_a_proof_of_unreachable_terrain(courtyard):
    """Report the search limit separately from running out of candidates."""
    with pytest.raises(ValueError, match="budget"):
        _walk_to(courtyard, courtyard.spawn, (4.5, 2, 0.5), 1, limit=1)


def test_wire_rounding_cannot_move_a_waypoint_into_empty_space(courtyard):
    """Reject the rounded TCP coordinate when it lands across the cell boundary."""
    edge = [1.999999999, 2, 0.5]
    assert courtyard.accepts_move((1.5, 2, 0.5), edge)
    assert not courtyard.accepts_move((1.5, 2, 0.5), (2, 2, 0.5))
    with pytest.raises(ValueError, match="route"):
        _walk_positions(courtyard, {"walk_waypoints": [{"position": edge, "radius": 0}]})
    assert _walk_positions(courtyard, {"walk_routes": [[edge]]}) == [courtyard.spawn]


def test_an_oversized_integer_is_not_a_valid_interaction_radius(courtyard):
    """Reject arbitrary-precision JSON integers before float conversion."""
    with pytest.raises(ValueError, match="waypoint"):
        _walk_positions(courtyard, {"walk_waypoints": [{"position": courtyard.spawn, "radius": 10**400}]})


def test_interaction_radius_can_reach_across_the_edge_of_a_cell(courtyard):
    """Stop on solid ground when the NPC centre is over an empty cell."""
    steps = _walk_to(courtyard, courtyard.spawn, (2.1, 2, 0.5), 0.15)
    assert 1.95 <= steps[-1][0] < 2
    assert all(courtyard.accepts_move(a, b) for a, b in zip([courtyard.spawn, *steps], steps))


@pytest.mark.parametrize(("available_missions", "available_silver"), [([101, 102, 103], 90), ([101, 102], 70)])
def test_audit_reports_silver_shortfall_from_one_reachable_mission_history(
    courtyard, tmp_path, available_missions, available_silver
):
    """Report the best wallet from one eligible chain, with independent alternatives."""
    output = tmp_path / "report.json"
    manifest = {
        "catalog": {"4": "Ore"},
        "profession": 1,
        "available_shops": [91],
        "available_missions": available_missions,
        "walk_waypoints": [{"position": [4.5, 2, 0.5], "radius": 1}],
    }
    shop = {
        "shop_id": 91,
        "scene_class": 41,
        "npc_data_id": 612,
        "radius": 1,
        "starting_balances": {"0": 0},
        "offers": {"62": {"item_id": 4, "buy_currency": 0, "buy_price": 100, "sell_currency": 0, "sell_price": 1}},
    }
    missions = [
        {
            "scene_class": 41,
            "mission_id": key,
            "prerequisite_id": prerequisite,
            "npc": {"data_id": 612, "position": [4.5, 2, 0.5], "radius": 1},
            "action": {"position": [4.5, 2, 0.5], "radius": 1},
            "silver": reward,
        }
        for key, prerequisite, reward in ((101, None, 70), (102, None, 60), (103, 101, 20))
    ]
    assert (
        report(
            {"targets": []},
            manifest,
            output,
            start_scene=courtyard,
            bag=BagProfile(1, {4: BagItem(1, True)}),
            missions=missions,
            shop=shop,
        )
        == 1
    )
    row = json.loads(output.read_text(encoding="utf-8"))[0]
    assert row["status"] == "missing"
    assert f"needs 100 silver, has {available_silver} on a verified mission path" in row["reason"]
