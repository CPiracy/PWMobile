"""Price ordered quest receipts per role, including branches and explicit costs."""

import json

import pytest
from quest_reward_replay import observed_paths, price_changes, price_history


def log(path, events, profession=0):
    """Write independent selection and turn-in observations for one test character."""
    rows = [dict(event="game_role_selected", role_id=5, profession=profession, level=1)]
    for key in events:
        rows.append(dict(event="game_mission_turned_in", role_id=5, mission_id=key))
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


@pytest.fixture
def rules():
    """Give the two independent scenarios mutually exclusive automatic successors."""
    return {
        11: {"action": {"choose_branch": {"left_mission_id": 12, "right_mission_id": 13}}},
        12: {"choice_prerequisite": 11, "action": {"speak": True}},
        13: {"choice_prerequisite": 11, "action": {"speak": True}},
        14: {"branch": {"profession": 4}, "action": {"read_message": True}},
        15: {"action": {"refine_gear": {"item_ids": [800], "level": 1}}, "client_steps": [400]},
        16: {"action": {"pay_silver": 5}},
    }


def test_independent_scenarios_do_not_pool_trades_or_choices(tmp_path, rules):
    """A zero grant is a step; a client prerequisite is never an extra reward."""
    a = log(tmp_path / "a.log", [9, 11, 12, 15, 16])
    b = log(tmp_path / "b.log", [11, 13, 14], 4)
    seen = observed_paths([a, b], rules, {17})
    assert seen == [
        dict(scenario=1, role=5, profession=0, steps=[11, 12, 15, 16]),
        dict(scenario=2, role=5, profession=4, steps=[11, 13, 14]),
    ]
    prices = {
        11: dict(experience=0, silver=0),
        12: dict(experience=3, silver=5, items=[dict(item_id=100, quantity=1)], profession_items={"0": 800}),
        15: dict(experience=4, silver=6),
        16: dict(experience=1, silver=0),
    }
    priced = price_history(seen[0], rules, prices, {"material_id": 100, "material_quantity": 1, "item_ids": [800]})
    assert priced["experience"] == 8 and priced["silver"] == 6
    assert priced["fees"] == 5 and priced["items"] == {800: 1}
    assert priced["required_items"] == {} and priced["required_silver"] == 0
    assert priced["steps"][2]["client_steps"] == [400]
    assert priced["steps"][2]["refined_item"] == 800
    assert len(priced["steps"]) == 4
    with pytest.raises(ValueError, match="price"):
        price_history(seen[1], rules, prices, None)


@pytest.mark.parametrize("events", [[11, 11], [11, 12, 13], [12], [14], [17]])
def test_conflicting_or_held_receipts_are_rejected(tmp_path, rules, events):
    """Reject duplicate claims, absent choices, wrong professions and held missions."""
    f = log(tmp_path / "history", events)
    with pytest.raises(ValueError):
        observed_paths([f], rules, {17})


def test_identical_replays_are_not_independent_trials(tmp_path, rules):
    """Do not count the same acceptance result twice after copying it."""
    first = log(tmp_path / "trial", [11, 12])
    second = tmp_path / "archived"
    second.write_bytes(first.read_bytes())
    with pytest.raises(ValueError, match="Duplicate"):
        observed_paths([first, second], rules, set())


def test_unrelated_activities_cannot_mix_roles_in_an_authored_history(tmp_path, rules):
    """Unpriced activity fixtures may reuse IDs without contributing any income."""
    activity = log(tmp_path / "events", [900])
    block = log(tmp_path / "second", [901], 4)
    activity.write_text(activity.read_text() + block.read_text())
    assert observed_paths([activity], rules, set()) == []
    activity.write_text(activity.read_text() + log(tmp_path / "third", [11], 4).read_text())
    with pytest.raises(ValueError, match="identity"):
        observed_paths([activity], rules, set())


def test_unpriced_external_material_and_earlier_fee_are_visible(rules):
    """A later grant cannot retroactively fund the initial debit."""
    path = dict(scenario=1, role=1, profession=0, steps=[16, 15])
    fee = dict(experience=0, silver=0)
    pay = dict(experience=1, silver=10)
    refinement = dict(material_id=101, material_quantity=2, item_ids=[800])
    data = price_history(path, rules, {16: fee, 15: pay}, refinement)
    assert data["silver"] == 5
    assert data["required_silver"] == 5
    assert data["required_items"] == {101: 2, 800: 1}
    with pytest.raises(ValueError, match="refinement"):
        price_history(path, rules, {16: fee, 15: pay}, None)


@pytest.mark.parametrize("detail", ["shared", "higher", "ladder"])
def test_does_not_infer_cost_of_unobserved_upgrade_sequences(rules, detail):
    """Multiple targets can share one operation; later grades may consume other materials."""
    path = dict(scenario=1, role=1, profession=0, steps=[15])
    settings = dict(material_id=101, material_quantity=1, item_ids=[800])
    if detail == "shared":
        rules[20] = rules[15]
        path["steps"].append(20)
    if detail == "higher":
        rules[15]["action"]["refine_gear"]["level"] = 2
    if detail == "ladder":
        settings["ladder"] = [{"material_quantity": 3}]
    prices = dict.fromkeys(path["steps"], dict(experience=1, silver=2))
    with pytest.raises(ValueError, match="operation"):
        price_history(path, rules, prices, settings)


def test_tier_changes_reuse_only_identical_histories(rules):
    """Validate incremental pricing against the complete recalculation."""
    paths = [dict(scenario=1, role=i, profession=0, steps=[11, i]) for i in [12, 13]]
    old = {key: dict(experience=1, silver=2) for key in (11, 12, 13)}
    current = old | {12: dict(experience=4, silver=7)}
    result = price_changes(paths, rules, old, current, None)
    assert result["changed_ids"] == [12]
    assert result["recalculated"] == 1
    assert result["histories"][0]["delta"] == dict(experience=3, silver=5)
    assert result["histories"][1]["delta"] == dict(experience=0, silver=0)
    assert result["verified_full"] is True
    assert old[12]["silver"] == 2
