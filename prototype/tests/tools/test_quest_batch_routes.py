"""Specify evidence and precedence for batch mission dependencies."""

import pytest
from quest_batch_routes import Admissions, resolve_routes, select_chains


def node(child=None, *, client=False, **other):
    """Build a catalog tuple from a plain successor and optional extra columns.

    Args:
        child: Ordinary successor, if any.
        client: Whether the step has no server quest state.
        other: Additional mounted columns.

    Returns:
        One numeric mission entry.
    """
    return client, ({"NextMisID0": child} if child else {}) | other, (4, 3)


def routes(graph, *, automatic=(), **policy):
    """Resolve all server-backed rows in a small fixture.

    Args:
        graph: Mounted ID and successor columns.
        automatic: IDs with a mounted completion trigger.
        policy: Operator approvals and missing conditions.

    Returns:
        Dependency plans indexed by server mission.
    """
    rows = {
        key: {"AutoAccept": str(int(key in automatic)), "AutoComit": "0", "AutoAcceptTrigerType": "1"}
        for key in graph
        if not graph[key][0]
    }
    return resolve_routes(graph, rows, Admissions.model_validate(policy), set())


def test_client_step_is_not_a_server_reward_or_a_new_root():
    """Bridge the ordered client segment exactly once to its server parent."""
    graph = {10: node(11), 11: node(12, client=True), 12: node(13, client=True), 13: node()}
    plan = routes(graph, independent=[10])
    assert plan[13].parents == (10,)
    assert plan[13].fields == {"client_steps": [11, 12]}
    assert 11 not in plan and 12 not in plan
    selected, held = select_chains(plan, {13}, lambda *args: None, existing={10})
    assert selected == [13] and not held
    assert routes(graph | {21: node(12)})[13].blocked


def test_or_retains_all_declared_parents_and_walks_each_active_leg():
    """An incomplete branch must not erase a supported alternative from the loader."""
    graph = {4: node(7), 5: node(7), 7: node(8), 8: node()}
    plan = routes(graph)
    assert plan[7].fields == {"prerequisite_alternatives": [4, 5]}
    for existing in [{4}, {5}, {4, 5}]:
        checks = []
        admitted, held = select_chains(plan, {7, 8}, lambda k, p: checks.append((k, p)), existing=existing)
        assert admitted == [7, 8] and not held
        assert checks == [(7, tuple(sorted(existing))), (8, (7,))]
    assert routes(graph | {5: node(7, NextMisID1=8)})[7].blocked


def test_automatic_links_retain_exact_column_and_reject_competing_triggers():
    """Build direct and waypoint transitions only for a unique automatic successor."""
    graph = {4: node(7), 7: node(9), 9: node(10, client=True), 10: node()}
    plan = routes(graph, automatic={7, 10})
    assert plan[7].fields == {"automatic_from": [{"mission_id": 4, "column": "NextMisID0"}]}
    assert plan[10].fields == {"client_steps": [9], "automatic_from": [{"mission_id": 7, "column": "NextMisID0"}]}
    fork = {4: node(7, NextMisID1=8), 7: node(), 8: node()}
    assert routes(fork, automatic={8})[8].fields["automatic_from"] == [{"mission_id": 4, "column": "NextMisID1"}]
    competing = routes(fork, automatic={7, 8})
    assert competing[7].blocked and competing[8].blocked


def test_profession_is_bound_to_a_real_branch_column():
    """Distinguish a known profession gate from a missing gate and an ordinary link."""
    graph = {4: node(NextWuXiaMisID0=7, NextFaShiMisID0=8), 7: node(), 8: node()}
    plan = routes(graph, professions={"NextWuXiaMisID0": 4})
    assert plan[7].fields == {"branch": {"column": "NextWuXiaMisID0", "profession": 4}}
    assert plan[8].blocked == "missing_profession"
    with pytest.raises(ValueError):
        routes(graph, professions={"NextMisID0": 1})


def test_toml_fills_only_missing_links_and_can_exclude_a_sibling():
    """Keep local prerequisites positive, explicit and disjoint from exclusions."""
    graph = {1: node(2), 2: node(), 3: node(), 4: node(), 5: node()}
    settings = {
        "2": {"excluded_missions": [5]},
        "3": {"prerequisite_id": 2},
        "4": {"prerequisite_any_of": [1, 3], "excluded_missions": [5]},
    }
    plan = routes(graph, conditions=settings)
    assert plan[2].fields == settings["2"] and plan[2].parents == (1,)
    assert plan[3].fields == settings["3"] and plan[3].parents == (2,)
    assert plan[4].fields == settings["4"] and plan[4].parents == (1, 3)
    assert select_chains(plan, {4}, lambda *args: None, existing={1}) == ([4], {})
    assert select_chains(plan, {4}, lambda *args: None)[1] == {4: "pending_parent"}
    for bad in [
        {"2": {"prerequisite_id": 3}},
        {"2": {"excluded_missions": [1]}},
        {"3": {"prerequisite_id": 100}},
        {"3": {"prerequisite_id": 3}},
        {"3": {"client_steps": [1]}},
        {"9": {"prerequisite_id": 1}},
    ]:
        with pytest.raises(ValueError):
            routes(graph, conditions=bad)
    with pytest.raises(ValueError):
        routes(graph, independent=[3], conditions=settings)


def test_catalog_profession_has_precedence_over_a_conflicting_number(tmp_path):
    """Match both localized identifiers including zero, without guessing by column order.

    Args:
        tmp_path: Isolated mounted profession records.
    """
    graph = {4: node(NextWarriorMisID0=7), 7: node()}
    rows = {7: {"AutoAccept": "0"}}
    table = tmp_path / "UpdateResPackage/ResData/test/Table"
    table.mkdir(parents=True)
    (table / "ProfessionConfig_Resource_JD.txt").write_text(
        "Id\tKnapsackIcon\tRoleIconSelect\n0\tbag_warrior\tselect_Warrior\n"
    )
    plan = resolve_routes(graph, rows, Admissions(), {4}, root=tmp_path)
    assert plan[7].fields["branch"]["profession"] == 0
    with pytest.raises(ValueError, match="conflicts"):
        resolve_routes(graph, rows, Admissions(professions={"NextWarriorMisID0": 1}), {4}, root=tmp_path)


@pytest.mark.parametrize("field", ["LogicID1", "EventTriggerID", "ScriptID", "AutoAccept", "AutoComit"])
def test_client_step_does_not_skip_an_external_condition(field):
    """Preserve required client events and secondary objectives for separate review.

    Args:
        field: A nonempty trigger on the intermediate client step.
    """
    graph = {1: node(2), 2: node(3, client=True), 3: node()}
    plan = resolve_routes(graph, {3: {"AutoAccept": "0"}}, Admissions(), {1}, steps={2: {field: "1"}})
    assert plan[3].parents == (1,)
    assert plan[3].fields == {"client_steps": [2]}
    assert plan[3].blocked == "client_condition"


def test_local_cycle_and_missing_authorization_do_not_block_other_routes():
    """Publish a valid neighboring chain without promoting unconnected local roots."""
    graph = {1: node(2), 2: node(), 3: node(), 4: node(), 5: node()}
    plan = routes(graph, independent=[1], conditions={"3": {"prerequisite_id": 4}, "4": {"prerequisite_id": 3}})
    selected, held = select_chains(plan, graph, lambda *args: None)
    assert selected == [1, 2]
    assert held == {3: "cyclic_dependency", 4: "cyclic_dependency", 5: "unapproved_entry"}


def test_duplicate_slots_keep_profession_but_never_collapse_two_classes():
    """Retain the real source column even when two slots point to one destination."""
    graph = {1: node(NextHeroMisID0=2, NextHeroMisID1=2), 2: node()}
    plan = routes(graph, professions={"NextHeroMisID0": 0, "NextHeroMisID1": 0})
    assert plan[2].fields == {"branch": {"column": "NextHeroMisID0", "profession": 0}}
    assert not plan[2].blocked
    graph[1] = node(NextHeroMisID0=2, NextOtherMisID0=2)
    assert routes(graph, professions={"NextHeroMisID0": 0, "NextOtherMisID0": 1})[2].blocked


def test_local_link_is_included_in_frontier_without_mutating_the_catalog():
    """Trace an unavailable local predecessor back to the real pending first step."""
    from audit_quest_balance import summarize_graph

    graph = {1: node(2), 2: node(), 3: node(4), 4: node()}
    result = summarize_graph(graph, {2, 3, 4}, {1}, local={3: [2]})
    assert result[4]["frontier_path"] == [4, 3, 2]
    assert result[3]["structure"] == "pending_server_parent"
    assert graph[2][1] == {}
    with pytest.raises(ValueError):
        summarize_graph(graph, {2, 3, 4}, {1}, local={4: [2]})


def test_catalog_and_local_automatic_targets_cannot_race():
    """Reject competition even if an operator supplied only one of the conditions."""
    graph = {4: node(7), 7: node(), 8: node()}
    rows = {key: {"AutoAccept": "1", "AutoAcceptTrigerType": str(trigger)} for key, trigger in [(7, 1), (8, 3)]}
    policy = Admissions.model_validate({"conditions": {"8": {"turn_in_trigger": 3, "prerequisite_id": 4}}})
    planned = resolve_routes(graph, rows, policy, {4})
    assert {route.blocked for route in planned.values()} == {"competing_automatic"}
    assert planned[8].parents == (4,)
    with pytest.raises(ValueError, match="Local trigger"):
        resolve_routes(graph | {9: node(8)}, rows, policy, {4, 9})


def test_forecast_counts_only_prepared_descendants_after_a_single_repair():
    """Distinct alternatives can overlap, while unrelated gates and client-only IDs stay closed."""
    from quest_batch_routes import Route, forecast_dependencies

    graph = {
        11: Route("direct", (10,)),
        12: Route("direct", (11,)),
        13: Route("direct", (12,), blocked="client_condition"),
        14: Route("direct", (13,)),
        15: Route("local", (10, 20), {"prerequisite_any_of": [10, 20]}),
        16: Route("direct", (10, 20)),
        17: Route("direct", (999,)),
        18: Route("direct", (5,), automatic_sibling=11),
        19: Route("automatic", (15,)),
        21: Route("direct", (5,)),
    }
    reasons = {key: "pending_parent" for key in graph}
    reasons.update(
        {10: "trigger", 20: "other_mechanic", 13: "client_condition", 18: "pending_automatic", 21: "no_ground_route"}
    )
    assert forecast_dependencies(graph, reasons, {5}) == {
        "waiting": 8,
        "distinct": 6,
        "by_blocker": {10: [11, 12, 15, 18, 19], 13: [14], 20: [15, 19]},
        "requires_more": [16, 17],
    }
