"""Exercise authored travel stops independently of merchant and inventory data."""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
import verify_quest_trade as verify
from test_compile_quest_trade_plan import inputs as inputs
from test_quest_trade_routes import world
from verify_quest_trade import TradeWorld

from pwm.config.mission_trade_cycle import TradeCycle
from pwm.game.global_inventory import BagItem, BagProfile


def test_only_confirmed_paired_cities_and_stops(inputs):
    """Match an explicitly enabled pair without implying a reverse connection.

    Args:
        inputs: Synthetic merchant schedule and local token policy.
    """
    plan, scenes = world(inputs, cross=True)
    config = TradeWorld.model_validate(
        dict(
            first_server_id=91,
            public_routes=[[4, 5]],
            stop=[dict(giver=500, recipient=501, position=[3.25, 2.5, 0.25])],
        )
    )
    routes, stops = config.resolve(plan, scenes)
    assert routes == {(4, 5)}
    assert stops == {(500, 501): (3.25, 2.5, 0.25)}


@pytest.mark.parametrize("error", ["foreign", "repeated", "off_surface", "inside", "unknown", "inactive", "private"])
def test_unusable_travel_rules_rejected(inputs, error):
    """Reject undeclared, unusable or contact-overlapping stops.

    Args:
        inputs: Synthetic merchant schedule and local token policy.
        error: Defect inserted into the test travel policy.
    """
    plan, scenes = world(inputs, cross=True)
    route = dict(giver=500, recipient=501, position=[3.25, 2.5, 0.25])
    config = dict(first_server_id=91, public_routes=[[4, 5]], stop=[route])
    if error == "foreign":
        route["recipient"] = 505
    elif error == "repeated":
        config["stop"].append(dict(route))
    elif error == "off_surface":
        route["position"][1] = 18.5
    elif error == "inside":
        route["position"] = list(plan.variants[0].steps[0].recipient.position)
    elif error == "unknown":
        config["public_routes"].append([5, 12])
    elif error == "inactive":
        config["public_routes"] = []
    else:
        del scenes[5]
    with pytest.raises(ValueError):
        TradeWorld.model_validate(config).resolve(plan, scenes)


def test_isolated_route_keeps_gameplay_services_on_the_original_maps(inputs):
    """Keep actual movement limits, contacts and services on every trade city.

    Args:
        inputs: Synthetic merchant schedule and local token policy.
    """
    plan, scenes = world(inputs, cross=True)
    city = scenes[4] = replace(scenes[4], move_speed=3.0, max_slide_grade=0.4, start_professions=(1,))
    scenes[11] = replace(city, class_id=11)
    result = verify.trade_cities(plan, scenes)
    assert set(result) == {4, 5}
    assert result[4].ground is city.ground
    assert result[4].npcs == city.npcs and result[4].spawn == city.spawn
    assert result[4].move_speed == 3.0 and result[4].max_slide_grade == 0.4
    assert result[4] is city and result[4].require_ground_contact
    assert scenes[4].start_professions == (1,)


def test_mount_trade_tokens_without_replacing_configured_inventory(inputs):
    """Preserve the previous items and reject a conflicting token declaration.

    Args:
        inputs: Synthetic merchant schedule and local token policy.
    """
    plan, _ = world(inputs)
    original = BagProfile(10, {101: BagItem(5, True)})
    mounted = verify.trade_inventory(plan, original)
    assert mounted.slots == original.slots and mounted.items[101] == original.items[101]
    tokens = {leg.debit.item_id for leg in plan.variants[0].steps}
    assert set(mounted.items) == {101} | tokens and set(original.items) == {101}
    with pytest.raises(ValueError, match="token"):
        verify.trade_inventory(plan, mounted)


@pytest.mark.parametrize("reason", ["missing", "private", "unchecked"])
def test_projection_cannot_turn_a_restricted_map_into_a_public_city(inputs, reason):
    """Refuse a rotation with an unverified city before creating a database.

    Args:
        inputs: Synthetic merchant schedule and local token policy.
        reason: Invalid member of the mounted map set.
    """
    plan, scenes = world(inputs, cross=True)
    if reason == "missing":
        del scenes[5]
    elif reason == "private":
        scenes[5] = replace(scenes[5], exit_to=4)
    else:
        scenes[5] = replace(scenes[5], require_ground_contact=False)
    with pytest.raises(ValueError, match="city 5"):
        verify.trade_cities(plan, scenes)


@pytest.mark.parametrize("blocked", [[], [51]])
def test_cli_marks_partial_runs_and_preserves_earlier_evidence(tmp_path, monkeypatch, capsys, blocked):
    """Keep an unsuccessful run visible and never overwrite an older result.

    Args:
        tmp_path: Isolated report directory.
        monkeypatch: Substitute a small route result for the mounted data check.
        capsys: Observe the CLI summary.
        blocked: One refused rotation or a clean proof.
    """
    output = tmp_path / "report.json"
    args = ["--profile", "world.toml", "--policy-dir", "local", "--output", str(output)]
    scope = "synthetic_trade_runtime_replay"
    monkeypatch.setattr(verify, "verify_trade", lambda *_: {"blocked_roots": blocked, "summary": {}, "scope": scope})
    assert verify.main(args) == (1 if blocked else 0)
    assert json.loads(capsys.readouterr().out) == {"blocked_roots": blocked, "scope": scope}
    content = output.read_bytes()
    with pytest.raises(FileExistsError):
        verify.main(args)
    assert output.read_bytes() == content


def test_verification_retains_original_per_step_audit(tmp_path, inputs, monkeypatch):
    """Preserve the geometry evidence from before adding the trial merchants.

    Args:
        tmp_path: Temporary policy directory.
        inputs: Merchant route with known contacts.
        monkeypatch: Replace local data and isolate the preflight audit.
    """
    plan, scenes = world(inputs)
    cycle = TradeCycle.model_validate(plan.model_dump(include=set(TradeCycle.model_fields)))
    city = scenes[4]
    original = replace(city, npcs=city.npcs[1:])
    monkeypatch.setattr(verify.ConfigFiles, "load", lambda _: SimpleNamespace(model=None))
    monkeypatch.setattr(verify, "resolve_scenario", lambda _: {})
    monkeypatch.setattr(
        verify, "parse_options", lambda *a, **k: (None, SimpleNamespace(game_profession_cdn_root=tmp_path))
    )
    monkeypatch.setattr(verify, "game_options", lambda _: (original, {"extra_scenes": (), "bag": BagProfile(10, {})}))
    monkeypatch.setattr(verify, "compile_trade_plan", lambda *a: plan)
    monkeypatch.setattr(verify, "prepare_trade_merchants", lambda *a, **k: (cycle, scenes))
    monkeypatch.setattr(verify, "read_profile_document", lambda _: {"first_server_id": 90, "public_routes": []})
    monkeypatch.setattr(verify, "world_options", lambda _: {})
    monkeypatch.setattr(verify, "run_trade_trials", lambda *a, **k: {"scope": "synthetic_trade_runtime_replay"})
    result = verify.verify_trade([], tmp_path)
    expected = verify.audit_trade_routes(plan, {4: original})
    assert result["original_routes"] == expected["summary"]
    assert result["original_route_audit"] == expected
    assert result["original_route_audit"]["steps"][0]["giver"]["status"] == "npc_missing"
