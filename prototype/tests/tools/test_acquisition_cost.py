"""Evaluate repeatable alternatives for one operator-defined character and target."""

import pytest
from acquisition_cost import compare


@pytest.mark.parametrize(
    ("tool", "document"),
    [
        (
            "acquisition_cost",
            '{"target":9,"quantity":1,"rates":{},"budget":2,"max_ratio":2,'
            '"sources":{"free":{"item":9},"free":{"item":10}}}',
        ),
        ("farm_cost", '{"pools":{},"pools":{}}'),
    ],
)
def test_duplicate_cost_input_stops_before_emitting_results(tool, document, tmp_path, monkeypatch, capsys):
    """Do not quote a price or a drop chance from silently replaced fields."""
    import acquisition_cost
    import farm_cost

    path = tmp_path / "policy.json"
    path.write_text(document, encoding="utf-8")
    args = [tool, str(path)] if tool == "acquisition_cost" else [tool, "--rules", str(path)]
    monkeypatch.setattr("sys.argv", args)
    with pytest.raises(SystemExit) as stopped:
        (acquisition_cost if tool == "acquisition_cost" else farm_cost).main()
    assert stopped.value.code == 2
    output = capsys.readouterr()
    assert not output.out
    assert "policy.json" in output.err and "Duplicate JSON field" in output.err
    assert path.read_text(encoding="utf-8") == document


def report(sources, **settings):
    """Compare two units of the requested item using configurable assumptions."""
    policy = {"target": 9, "quantity": 2, "rates": {"silver": 10}, "budget": 20, "max_ratio": 2}
    return compare(dict(policy, sources=sources, **settings))


@pytest.mark.parametrize(
    ("price", "chance", "best", "spread", "over"),
    [
        (10, 0.1, "shop", True, False),
        (100, 1, "hunt", True, False),
        (100, 0.1, "hunt", False, False),
        (110, 0.05, "shop", False, True),
    ],
)
def test_same_quantity_compares_earning_and_victories(price, chance, best, spread, over):
    """Separate an unusually easy source from an excessive absolute cost."""
    result = report(
        {
            "hunt": {"item": 9, "success": chance},
            "shop": {"item": 9, "cost": {"silver": price}},
        }
    )
    assert result["routes"][0]["source"] == best
    assert result["imbalanced"] is spread
    assert result["over_budget"] is over
    assert result["routes"][0]["effort"] == min(2 + 2 * price / 10, 2 / chance)


def test_mixed_recipe_charges_failed_attempts_and_recalculates_dependent_prices():
    """Choose one cheap source per component and account for each failed craft."""
    sources = {
        "shop": {"item": 9, "cost": {"silver": 160}},
        "craft": {"item": 9, "materials": {"2": 1, "3": 2}, "success": 0.5, "cost": {"silver": 5}},
        "buy ore": {"item": 2, "cost": {"silver": 10}},
        "hunt ore": {"item": 2, "success": 0.1},
        "buy wood": {"item": 3, "cost": {"silver": 100}},
        "gather wood": {"item": 3},
    }
    result = report(sources)
    best = result["routes"][0]
    assert best["source"] == "craft"
    assert best["attempts"] == {"craft": 4, "buy ore": 4, "gather wood": 8}
    assert best["expenses"] == {"silver": 60}
    assert best["effort"] == 22
    assert result["over_budget"] is True
    assert result["imbalanced"] is False
    sources["buy ore"]["cost"]["silver"] = 100
    changed = report(sources)
    assert changed["routes"][0]["source"] == "shop"
    assert changed["routes"][1]["attempts"]["hunt ore"] == 40
    assert changed["routes"][1]["effort"] == 54
    assert best["effort"] == 22


def test_fixing_an_ingredient_price_can_make_a_dependent_recipe_too_expensive():
    """Recalculate the entire purchase and dependent recipe after one price edit."""
    sources = {
        "shop": {"item": 9, "cost": {"silver": 30}},
        "craft": {"item": 9, "materials": {"2": 2}},
        "mine": {"item": 2, "success": 0.1},
        "ore": {"item": 2, "cost": {"silver": 5}},
    }
    cheap = report(sources)
    assert [row["effort"] for row in cheap["routes"]] == [8, 8]
    assert cheap["imbalanced"] is False
    assert report(sources, target=2)["imbalanced"] is True
    sources["ore"]["cost"]["silver"] = 90
    assert report(sources, target=2)["imbalanced"] is False
    changed = report(sources)
    assert [row["effort"] for row in changed["routes"]] == [8, 42]
    assert changed["imbalanced"] is True
    assert changed["over_budget"] is False


def test_equal_expensive_routes_and_exact_limits():
    """Distinguish a consistent but excessive cost from the exact policy boundaries."""
    sources = {"shop": {"item": 9, "cost": {"silver": 190}}, "hunt": {"item": 9, "success": 0.05}}
    result = report(sources)
    assert [row["effort"] for row in result["routes"]] == [40, 40]
    assert result["over_budget"] is True
    assert result["imbalanced"] is False
    sources["hunt"]["success"] = 0.1
    result = report(sources)
    assert result["over_budget"] is False
    assert result["imbalanced"] is False


def test_unknown_rate_or_missing_ingredient_does_not_make_a_route_free():
    """Retain unresolved paths and avoid a false claim that all routes are expensive."""
    result = report(
        {
            "buy": {"item": 9, "cost": {"gold": 3}},
            "forge": {"item": 9, "materials": {"7": 1}},
            "hunt": {"item": 9, "success": 0.01},
        }
    )
    assert result["over_budget"] is None
    assert result["imbalanced"] is None
    assert result["routes"][0]["effort"] == 200
    assert result["missing_rates"] == ["gold"]
    assert result["missing_items"] == [7]


def test_only_craft_route_needs_an_independent_input_to_break_a_cycle():
    """Require a real source for the intermediate even when another ingredient is available."""
    sources = {
        "forge": {"item": 9, "materials": {"2": 1, "3": 2}},
        "recycle": {"item": 2, "materials": {"9": 1}},
        "timber": {"item": 3},
    }
    blocked = report(sources)
    assert blocked["cycles"] == [[9, 2, 9]]
    assert blocked["routes"] == []
    assert blocked["over_budget"] is None
    opened = report(sources | {"ore": {"item": 2}})
    (route,) = opened["routes"]
    assert route["attempts"] == {"forge": 2, "ore": 2, "timber": 4}
    assert route["effort"] == 8


def test_cycle_keeps_an_independent_source_and_excludes_self_financing():
    """Do not count material from a reverse conversion of the target as free."""
    result = report(
        {
            "craft": {"item": 9, "materials": {"2": 1}},
            "recycle": {"item": 2, "materials": {"9": 1}},
            "mine": {"item": 2},
        }
    )
    assert result["routes"][0]["attempts"] == {"craft": 2, "mine": 2}
    assert result["cycles"] == [[9, 2, 9]]


@pytest.mark.parametrize(
    "change",
    [
        {"quantity": 0},
        {"rates": {"gold": 0}},
        {"max_ratio": 0.5},
        {"budget": -1},
        {"quantity": True},
        {"stock": {"silver": 1}},
    ],
)
def test_bad_policy_is_rejected(change):
    """Reject invalid quantities and accidental deductions from nonrepeatable stock."""
    with pytest.raises(ValueError):
        report({"hunt": {"item": 9}}, **change)


def test_long_chain_reprices_a_shared_intermediate_without_recursion():
    """Compare two distant ends of a chain with identical alternative recipes."""
    size = 1600
    sources = {"ore": {"item": 1}}
    for item in range(2, size + 1):
        for prefix in ("a", "b"):
            sources[f"{prefix}{item}"] = {"item": item, "materials": {str(item - 1): 1}}
    route = report(sources, target=size)["routes"][0]
    assert route["effort"] == 2 * size
    assert route["attempts"]["ore"] == 2
    assert len(route["attempts"]) == size
    sources["gift"] = {"item": 1500}
    shorter = report(sources, target=size)["routes"][0]
    assert shorter["effort"] == 202
    assert shorter["attempts"]["gift"] == 2
    assert "ore" not in shorter["attempts"]


def test_large_integral_costs_remain_distinguishable():
    """Keep distinct integer bills even beyond exact double precision."""
    price = 2**53
    sources = {"a": {"item": 9, "cost": {"gold": price}}, "b": {"item": 9, "cost": {"gold": price - 1}}}
    result = report(sources, quantity=1, rates={"gold": 1}, budget=price, max_ratio=1)
    assert result["imbalanced"] is True
    assert result["over_budget"] is False
    assert [row["effort"] for row in result["routes"]] == [price, price + 1]


def test_two_interdependent_components_can_use_a_real_exit_but_not_the_product():
    """Charge each shared input independently and avoid a spurious reverse recipe."""
    sources = {
        "assemble": {"item": 9, "materials": {"2": 1, "3": 2}},
        "reverse": {"item": 2, "materials": {"9": 1}},
        "process": {"item": 3, "materials": {"2": 1}},
        "recover": {"item": 2, "materials": {"3": 1}},
        "direct": {"item": 9},
        "mine": {"item": 2, "success": 0.1},
        "irrelevant": {"item": 5, "materials": {"6": 1}},
    }
    result = report(sources)
    assert result["missing_items"] == []
    assert result["routes"][1]["attempts"] == {"assemble": 2, "process": 4, "mine": 60}
    assert [9, 2, 9] in result["cycles"]
    assert result == report(dict(reversed(sources.items())))
