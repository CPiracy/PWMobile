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


def test_first_level_profession_gate_allows_only_a_server_root_with_a_manual_report():
    """Never infer an independent invitation from missing data or a higher-level gate."""
    row = {
        "AutoAccept": "0",
        "AutoAcceptTrigerType": "1",
        "AutoComit": "0",
        "EventTriggerID": "-1",
        "ScriptID": "-1",
        "ComitNpcDataID": "52",
        "AceptNpcDataID": "-1",
    }
    access = {"10": {"min_level": 1, "professions": [0, 1]}}

    def select(data, grants, *, parent=False, kind=(4, 3), enabled=True):
        """Resolve the same contact with optional changes in entry provenance."""
        graph = {10: (False, {}, kind)}
        if parent:
            graph[9] = node(10)
        return resolve_routes(
            graph, {10: data}, Admissions(profession_report_entries=enabled), {9} if parent else set(), access=grants
        )[10]

    assert not select(row, access).blocked
    assert select(row, access, enabled=False).blocked == "unapproved_entry"
    for invalid in (
        {},
        {"10": {"min_level": 1}},
        {"10": {"min_level": 3, "professions": [1]}},
        {"10": {"min_level": 1, "professions": [0], "excluded": [8]}},
    ):
        assert select(row, invalid).blocked == "unapproved_entry"
    assert select(row, access, parent=True).parents == (9,)
    assert select(row, access, kind=(14, 3)).blocked == "unapproved_entry"
    for changed in ({"EventTriggerID": "10"}, {"ComitNpcDataID": "-1"}, {"ScriptID": "5"}, {"AutoComit": "1"}):
        assert select(row | changed, access).blocked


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


def test_grounded_if_unspecified_requires_direct_automatic_walk():
    """The local ground assumption is tied to one primary automatic catalog edge."""
    graph = {4: node(7), 7: (False, {}, (12, 5))}
    settings = {"7": {"grounded_if_unspecified": True}}
    plan = routes(graph, automatic={7}, conditions=settings)
    assert plan[7].fields == {
        "automatic_from": [{"mission_id": 4, "column": "NextMisID0"}],
        "grounded_if_unspecified": True,
    }
    with pytest.raises(ValueError):
        routes(graph, conditions=settings)
    with pytest.raises(ValueError):
        routes({4: node(NextMisID1=7), 7: graph[7]}, automatic={7}, conditions=settings)
    with pytest.raises(ValueError):
        routes({4: node(7), 7: node()}, automatic={7}, conditions=settings)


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


@pytest.mark.parametrize(
    "existing, candidates, blocked, expected, reasons",
    [
        ({1}, {2, 3}, set(), [2, 3], {}),
        (set(), {1, 2, 3}, set(), [1, 2, 3], {}),
        (set(), {2, 3}, set(), [], {2: "pending_parent", 3: "pending_parent"}),
        ({1}, {2, 3}, {3}, [2], {3: "bad_handoff"}),
        ({1}, {2, 3}, {2}, [], {2: "bad_handoff", 3: "pending_parent"}),
    ],
)
def test_alternative_cycle(existing, candidates, blocked, expected, reasons):
    """Reach an OR cycle only through approved and checked external entries.

    Args:
        existing: Already available mission IDs.
        candidates: New mission IDs under review.
        blocked: Mission IDs with failed handoffs.
        expected: Admitted IDs in discovery order.
        reasons: Expected rejection reasons.
    """
    plan = routes({1: node(2), 2: node(3), 3: node(2)}, independent=[1])
    checks = []

    def check(key, parents):
        """Record all handoffs and reject unsupported missions."""
        checks.append((key, parents))
        if key in blocked:
            raise ValueError("bad_handoff")

    assert select_chains(plan, candidates, check, existing=existing) == (expected, reasons)
    if 3 in expected:
        assert (2, (1,)) in checks
        assert (2, (1, 3)) not in checks


@pytest.mark.parametrize("independent_back_edge", [False, True])
def test_back_edge_is_only_ignored_when_it_requires_the_target(independent_back_edge):
    """Keep every alternative that can precede the target in a role history.

    Args:
        independent_back_edge: Whether the back edge has a second external entry.
    """
    from quest_batch_routes import Route

    plan = {
        2: Route("alternatives", (1, 3), {"prerequisite_alternatives": [1, 3]}),
        3: Route("alternatives", (2, 4), {"prerequisite_alternatives": [2, 4]})
        if independent_back_edge
        else Route("direct", (2,)),
        5: Route("direct", (1,)),
    }
    checks = []
    selected, held = select_chains(plan, plan, lambda k, p: checks.append((k, p)), existing={1, 4})
    if independent_back_edge:
        assert selected == [5]
        assert held == {2: "nonlinear_dependency", 3: "nonlinear_dependency"}
        assert checks == [(5, (1,))]
    else:
        assert selected == [5, 2, 3] and not held
        assert checks == [(5, (1,)), (2, (1,)), (3, (2,))]
        assert plan[2].fields["prerequisite_alternatives"] == [1, 3]


@pytest.mark.parametrize("sibling_available", [False, True])
def test_alternative_cycle_requires_automatic_sibling(sibling_available):
    """Require every sibling rule even with a viable external entry.

    Args:
        sibling_available: Whether the mandatory neighboring rule is enabled.
    """
    from quest_batch_routes import Route

    plan = {
        2: Route("alternatives", (1, 3), {"prerequisite_alternatives": [1, 3]}, automatic_sibling=4),
        3: Route("direct", (2,)),
    }
    selected, held = select_chains(plan, plan, lambda *_: None, existing={1, 4} if sibling_available else {1})
    assert selected == ([2, 3] if sibling_available else [])
    assert held == ({} if sibling_available else {2: "pending_automatic", 3: "pending_parent"})


def test_acyclic_alternative_preserves_topological_checks():
    """Keep the old order and the full active handoff set in acyclic graphs."""
    from quest_batch_routes import Route

    plan = {
        2: Route("alternatives", (1, 3), {"prerequisite_alternatives": [1, 3]}),
        3: Route("direct", (4,)),
        4: Route("direct", (1,)),
        5: Route("direct", (1,)),
    }
    checks = []
    assert select_chains(plan, reversed(plan), lambda k, p: checks.append((k, p)), existing={1}) == ([4, 5, 3, 2], {})
    assert checks == [(4, (1,)), (5, (1,)), (3, (4,)), (2, (1, 3))]


def test_closed_alternative_cycle_has_no_external_entry():
    """Reject every member of an OR cycle whose alternatives remain internal."""
    from quest_batch_routes import Route

    plan = {
        2: Route("alternatives", (3, 4), {"prerequisite_alternatives": [3, 4]}),
        3: Route("direct", (2,)),
        4: Route("direct", (2,)),
    }
    checks = []
    assert select_chains(plan, plan, lambda *args: checks.append(args)) == (
        [],
        {2: "cyclic_dependency", 3: "cyclic_dependency", 4: "cyclic_dependency"},
    )
    assert not checks


@pytest.mark.parametrize("blocked", [None, "unsupported_action"])
def test_independent_cycle_with_known_blocker(blocked):
    """Retain an available alternative when the other branch is definitely rejected.

    Args:
        blocked: Explicit reason the second candidate cannot be reviewed.
    """
    from quest_batch_routes import Route

    plan = {
        2: Route("alternatives", (1, 3), {"prerequisite_alternatives": [1, 3]}),
        3: Route("alternatives", (2, 4), {"prerequisite_alternatives": [2, 4]}, blocked=blocked),
    }
    checks = []
    result = select_chains(plan, plan, lambda k, p: checks.append((k, p)), existing={1, 4})
    if blocked:
        assert result == ([2], {3: blocked})
        assert checks == [(2, (1,))]
    else:
        assert result == ([], {2: "nonlinear_dependency", 3: "nonlinear_dependency"})
        assert not checks


def test_unknown_entry_to_independent_cycle_is_pending():
    """Distinguish a missing external entry from a closed component."""
    from quest_batch_routes import Route

    plan = {
        2: Route("alternatives", (1, 3), {"prerequisite_alternatives": [1, 3]}),
        3: Route("alternatives", (2, 4), {"prerequisite_alternatives": [2, 4]}),
    }
    assert select_chains(plan, plan, lambda *_: pytest.fail("unexpected handoff")) == (
        [],
        {2: "pending_parent", 3: "pending_parent"},
    )


def test_linearization_respects_all_required_siblings_and_preserves_input():
    """An otherwise independent alternative may be blocked by a mandatory prerequisite."""
    from pwm.config.mission_catalog import linearize_prerequisites

    incoming = {2: (1, 3), 3: (2, 4, 5), 5: (2,)}
    alternatives = {2: (1, 3), 3: (2, 4)}
    expected = {2: (1,), 3: (2, 4, 5), 5: (2,)}
    assert linearize_prerequisites(incoming, alternatives, existing={1, 4}) == expected
    assert incoming == {2: (1, 3), 3: (2, 4, 5), 5: (2,)}
    assert alternatives == {2: (1, 3), 3: (2, 4)}


def test_unknown_alternative_does_not_create_an_independent_back_edge():
    """Use a known root while retaining a missing declared alternative."""
    from quest_batch_routes import Route

    plan = {
        2: Route("alternatives", (1, 3), {"prerequisite_alternatives": [1, 3]}),
        3: Route("alternatives", (2, 4), {"prerequisite_alternatives": [2, 4]}),
    }
    checks = []
    assert select_chains(plan, plan, lambda k, p: checks.append((k, p)), existing={1}) == ([2, 3], {})
    assert checks == [(2, (1,)), (3, (2,))]


def test_failed_independent_entry_does_not_prevent_other_cycle_entry():
    """Use actual successful prerequisites when deciding whether a back edge is independent."""
    from quest_batch_routes import Route

    plan = {
        2: Route("alternatives", (1, 3), {"prerequisite_alternatives": [1, 3]}),
        3: Route("alternatives", (2, 4), {"prerequisite_alternatives": [2, 4]}),
        4: Route("root"),
    }
    checks = []

    def check(key, parents):
        """Reject the independent root before reviewing its cycle neighbors."""
        checks.append((key, parents))
        if key == 4:
            raise ValueError("bad_handoff")

    assert select_chains(plan, plan, check, existing={1}) == ([2, 3], {4: "bad_handoff"})
    assert checks == [(4, ()), (2, (1,)), (3, (2,))]


@pytest.mark.parametrize("blocked_by_target", [False, True])
def test_unreachable_alternative_cycle_cannot_hide_working_entry(blocked_by_target):
    """Publish an independent entry beside a closed or externally gated branch.

    Args:
        blocked_by_target: Whether the unavailable branch also depends on the target.
    """
    from quest_batch_routes import Route

    plan = {
        2: Route("alternatives", (1, 3), {"prerequisite_alternatives": [1, 3]}),
        3: Route("direct", (2, 4)) if blocked_by_target else Route("direct", (4,)),
        4: Route("direct", (3,)),
    }
    checks = []
    assert select_chains(plan, plan, lambda k, p: checks.append((k, p)), existing={1}) == (
        [2],
        {3: "cyclic_dependency", 4: "cyclic_dependency"},
    )
    assert checks == [(2, (1,))]
