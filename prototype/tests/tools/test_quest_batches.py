"""Verify admission and contact checks for batches of local mission rules."""

import pytest
from compile_quest_balance import Goal, offer_action
from compile_quest_batches import blocked_routes, infer_offer
from quest_batch_routes import Admissions, resolve_routes, select_chains


@pytest.fixture
def direct():
    """Describe an ordinary, manually accepted trip between NPC contacts."""
    return dict(
        AutoAccept="0",
        AutoComit="0",
        AutoAcceptTrigerType="1",
        ScriptID="0",
        EventTriggerID="0",
        LogicID1="-1",
        LogicID2="-1",
        AceptNpcDataID="300",
        ComitNpcDataID="301",
        AceptNpcSceneID="40",
        ComitNpcSceneID="40",
        TarNpcSceneID0="40",
        TarNpcDataID0="301",
        AceptPosX="10",
        AceptPosZ="3",
        ComitPosX="1",
        ComitPosZ="3",
        TarPosX0="1",
        TarPosY0="2",
        TarPosZ0="3",
        AceptIsFly="0",
        ComitIsFly="0",
        TarPosIsFly0="0",
    )


@pytest.mark.parametrize(
    ("kind", "pair", "params", "action"),
    [
        ("speak", (4, 3), {}, {"speak": True}),
        (
            "reach",
            (4, 5),
            {"radius": 0.5},
            {"reach": {"point": "target", "radius": 0.5, "requires_interaction": False}},
        ),
        ("wait", (4, 12), {"seconds": 9}, {"countdown_seconds": 9}),
        ("pay_silver", (4, 16), {"counts": [14]}, {"pay_silver": 14}),
        ("reach_level", (2, 8), {"level": 7, "stage": 0}, {"reach_level": 7}),
    ],
)
def test_infer_exact_action(direct, kind, pair, params, action):
    """Select a typed objective, never the default reward on acceptance.

    Args:
        direct: Manual contacts in one scene.
        kind: Objective to price.
        pair: Numeric mission family and action.
        params: Author-defined requirements.
        action: Expected server action.
    """
    goal = Goal(ids=[890], kind=kind, pay="local", **params)
    offer = infer_offer(goal, pair, direct, independent=False)

    assert offer_action(goal, offer) == action
    assert not offer.open_at_npc and not offer.open_at_delivery


@pytest.mark.parametrize(
    "change",
    [
        {"AutoAccept": "1"},
        {"AutoComit": "1"},
        {"AutoAcceptTrigerType": "11"},
        {"EventTriggerID": "51"},
        {"LogicID1": "42"},
        {"ScriptID": "9"},
        {"TarPosIsFly0": "1"},
        {"ComitNpcSceneID": "41"},
        {"ComitNpcDataID": "-1"},
        {"ComitNpcDataID": "300"},
    ],
)
def test_hidden_conditions_are_not_contact_offers(direct, change):
    """Reject implicit activity gates and unsupported contact layouts.

    Args:
        direct: Ordinary contact fields.
        change: A restriction that cannot be discharged by a conversation.
    """
    with pytest.raises(ValueError):
        infer_offer(Goal(ids=[992], kind="speak", pay="local"), (4, 3), direct | change, independent=True)


@pytest.mark.parametrize(
    "flags,reason",
    [
        ((-1, -1, -1), "movement_unspecified"),
        ((-1, 0, 0), "movement_unspecified"),
        ((-1, 1, 0), "flight"),
        ((0, 0, 1), "flight"),
        ((0, 2, 0), "movement_invalid"),
    ],
)
def test_unknown_movement_does_not_assert_flight(direct, flags, reason):
    """Keep unknown movement pending without counting it as a flying objective."""
    row = direct | dict(zip(("AceptIsFly", "ComitIsFly", "TarPosIsFly0"), flags, strict=True))
    with pytest.raises(ValueError, match=f"^{reason}$"):
        infer_offer(Goal(ids=[992], kind="speak", pay="local"), (4, 3), row, independent=True)


def test_unlinked_side_contact_requires_specific_permission(direct):
    """Only permit a missing giver at an authorized standalone dialogue.

    Args:
        direct: Contact data for a local manual mission.
    """
    goal = Goal(ids=[90], kind="speak", pay="local")
    fields = direct | {"AceptNpcDataID": "-1", "AceptNpcSceneID": "-1"}
    assert infer_offer(goal, (4, 3), fields, independent=True).open_at_delivery
    for pair, independent in [((4, 3), False), ((12, 3), True), ((4, 5), True)]:
        with pytest.raises(ValueError):
            infer_offer(goal, pair, fields, independent=independent)


@pytest.mark.parametrize("event", [-1, 890])
def test_survey_requires_a_checked_pickup_and_departure(direct, event):
    """Bind the intermediate pickup to an area and a distinct private destination.

    Args:
        direct: Mounted contact data.
        event: Optional matching local arrival event.
    """
    goal = Goal(ids=[890], kind="survey", pay="local", radius=0.5)
    departure = direct | {
        "AutoComit": "1",
        "EventTriggerID": str(event),
        "AceptNpcDataID": "-1",
        "AceptPosX": "1",
        "AceptPosY": "2",
        "ComitNpcSceneID": "-1",
        "ComitNpcDataID": "-1",
        "ComitPosX": "-1",
        "ComitPosY": "-1",
        "ComitPosZ": "-1",
        "TarNpcDataID0": "-1",
        "TarNpcSceneID0": "50",
    }
    fields = {"client_steps": [889], "pickup_counts": "cdn"}
    offer = infer_offer(goal, (2, 7), departure, independent=False, conditions=fields)
    assert offer_action(goal, offer) == {"arrival_scene": 50, "departure_radius": 0.5}
    assert offer.event_id == (event if event > 0 else None)
    for change in (
        {"ComitNpcDataID": "99"},
        {"EventTriggerID": "891"},
        {"TarPosZ0": "10"},
        {"AutoComit": "0"},
        {"TarNpcSceneID0": "40"},
        {"ScriptID": "9"},
        {"LogicID1": "42"},
    ):
        with pytest.raises(ValueError):
            infer_offer(goal, (2, 7), departure | change, independent=False, conditions=fields)
    with pytest.raises(ValueError):
        infer_offer(goal, (2, 7), departure, independent=False, conditions={"client_steps": [889]})


@pytest.mark.parametrize(("script", "event"), [(-1, -1), (76, 890)])
def test_private_walk_requires_manual_acceptance_and_a_mounted_point(direct, script, event):
    """Keep local walk authorization separate from a real arrival and movement.

    Args:
        direct: Numeric fields of a manual mission.
        script: Optional controller of the private scene.
        event: Optional matching arrival marker.
    """
    goal = Goal(ids=[890], kind="reach", pay="local", radius=0.5)
    fields = direct | {
        f"{prefix}{suffix}": "-1"
        for prefix in ("Acept", "Comit")
        for suffix in ("NpcDataID", "NpcSceneID", "PosX", "PosY", "PosZ")
    }
    fields.update(AutoComit="1", IsCanAbandon="1", TarNpcDataID0="-1", ScriptID=str(script), EventTriggerID=str(event))
    approval = {"accept_in_arrival": True}
    offer = infer_offer(goal, (2, 5), fields, independent=False, conditions=approval)
    assert offer.accept_in_arrival and offer.turn_in_on_move and not offer.automatic_from
    assert offer_action(goal, offer) == {"reach": {"point": "target", "radius": 0.5, "requires_interaction": False}}
    for edit in (
        {"ComitNpcDataID": "45"},
        {"AutoAccept": "1"},
        {"AutoComit": "0"},
        {"TarPosIsFly0": "1"},
        {"EventTriggerID": "892"},
        {"TarNpcSceneID0": "-1"},
        {"TarNpcDataID0": "42"},
        {"LogicID1": "43"},
        {"TarPosX0": "-1", "TarPosY0": "-1", "TarPosZ0": "-1"},
    ):
        with pytest.raises(ValueError):
            infer_offer(goal, (2, 5), fields | edit, independent=False, conditions=approval)
    with pytest.raises(ValueError):
        infer_offer(goal, (2, 5), fields, independent=False)
    with pytest.raises(ValueError):
        infer_offer(goal, (2, 5), fields, independent=True, conditions=approval)


@pytest.mark.parametrize("mistake", ["other_event", "wrong_copy_script", "unrelated_portal", "public_parent"])
def test_private_walk_requires_its_predecessor_and_scene_script(tmp_path, mistake):
    """Prevent unrelated portals, events and controllers from completing a mission.

    Args:
        tmp_path: Directory for synthetic scene and controller data.
        mistake: Which source reference to change after checking a valid route.
    """
    from types import SimpleNamespace

    from pwm.config.mission_rules import validate_walk_source

    root = tmp_path / "UpdateResPackage/ResData/test/Table"
    root.mkdir(parents=True)
    (root / "SceneClass_JD.txt").write_text("Id\tCopySceneID\n6\t51\n")
    (root / "CopyScene_JD.txt").write_text("Id\tScriptID\n51\t9\n")
    parent = {"action": {"arrival_scene": 6}}
    target = {"TarNpcSceneID0": "6"}
    rule = SimpleNamespace(script_id=9, event_id=7001)
    validate_walk_source(tmp_path, 7001, parent, target, rule)
    if mistake == "other_event":
        rule.event_id = 7002
    elif mistake == "wrong_copy_script":
        rule.script_id = 10
    elif mistake == "unrelated_portal":
        target["TarNpcSceneID0"] = "7"
    else:
        parent = {"action": {}, "turn_in_on_public_move": True, "scene_class": 6}
        rule.event_id = rule.script_id = None
    with pytest.raises(ValueError):
        validate_walk_source(tmp_path, 7001, parent, target, rule)


def test_chains_are_order_independent_and_stop_at_failed_edges():
    """Resolve children only after a reachable parent with no branch ambiguity."""
    graph = {
        40: (False, {"NextMisID0": 32}, (4, 3)),
        32: (False, {"NextMisID0": 12}, (4, 3)),
        12: (False, {}, (4, 3)),
        60: (False, {"NextMisID0": 61}, (4, 3)),
        61: (False, {"NextMisID0": 60}, (4, 3)),
        70: (False, {"NextMisID0": 71, "NextMisID1": 72}, (4, 3)),
        71: (False, {}, (4, 3)),
        72: (False, {}, (4, 3)),
        80: (True, {"NextMisID0": 81}, (4, 14)),
        81: (False, {}, (4, 3)),
        90: (False, {"NextMisID0": 92}, (4, 3)),
        91: (False, {"NextMisID0": 92}, (4, 3)),
        92: (False, {}, (4, 3)),
        99: (False, {}, (4, 3)),
    }
    calls = []

    def check(key, parent):
        """Refuse one contact as if the route crossed a missing floor.

        Args:
            key: Mission ID to check.
            parent: Confirmed direct predecessor, if any.
        """
        calls.append((key, parent))
        if key == 32:
            raise ValueError("unreachable contact")

    ids = set(graph) - {80, 90, 91}
    routes = resolve_routes(graph, dict.fromkeys(ids, {"AutoAccept": "0"}), Admissions(independent=[40, 70]), {90, 91})
    selected, held = select_chains(routes, ids, check)
    assert selected == [40, 70]
    assert set(calls) == {(40, ()), (70, ()), (32, (40,))}
    assert held[32] == "unreachable contact"
    assert held[12] == held[92] == "pending_parent"
    assert held[60] == held[61] == "cyclic_dependency"
    assert held[71] == held[72] == "conditional_link"
    assert held[81] == "ambiguous_client_route"
    assert held[99] == "unapproved_entry"


def test_walk_discards_failed_chain_and_checks_the_actual_radius(monkeypatch):
    """Walk both contacts and reject a gap on the second segment.

    Args:
        monkeypatch: Inject a bounded planner that rejects the second segment.
    """
    from types import SimpleNamespace

    import compile_quest_batches as batch

    npc = SimpleNamespace(area=SimpleNamespace(position=(1.0, 0.0, 2.0), radius=3.0))
    turn_in = SimpleNamespace(area=SimpleNamespace(position=(6.0, 0.0, 4.0), radius=2.0))
    mission = SimpleNamespace(
        npc=npc,
        turn_in_npc=turn_in,
        action=turn_in.area,
        visit_before_speech=None,
        copy_scene=None,
        pickup_prerequisite=None,
    )
    steps = []

    def blocked(scene, start, area, *, require_step=False, pickup=False):
        """Refuse the second walking segment after moving the role.

        Args:
            scene: Selected test map.
            start: Last confirmed position.
            area: Requested contact.
            require_step: Whether to require motion inside a trigger.
            pickup: Whether the destination is a pickup object.

        Returns:
            The first completed movement.
        """
        steps.append((start, area.radius, require_step))
        if area == turn_in.area:
            raise AssertionError("gap")
        return [npc.area.position]

    monkeypatch.setattr(batch, "route_to", blocked)
    with pytest.raises(ValueError, match="no_ground_route"):
        batch.walk(None, mission, (0.0, 0.0, 0.0), "speak")
    assert steps == [((0.0, 0.0, 0.0), 3.0, False), ((1.0, 0.0, 2.0), 2.0, False)]


def test_extension_can_start_at_an_existing_server_handoff():
    """Grow a reviewed route without replaying or opening its previous job."""
    graph = {
        42: (False, {"NextMisID0": 20}, (4, 3)),
        20: (False, {"NextMisID0": 21}, (4, 3)),
        21: (False, {}, (4, 3)),
        65: (True, {"NextMisID0": 66}, (4, 3)),
        66: (False, {}, (4, 3)),
    }
    source = {42, 65}
    visits = []
    ids = {20, 21, 66}
    routes = resolve_routes(graph, dict.fromkeys(ids, {"AutoAccept": "0"}), Admissions(), source)
    admitted, held = select_chains(routes, ids, lambda key, parents: visits.append((key, parents)), existing=source)
    assert admitted == [20, 21]
    assert visits == [(20, (42,)), (21, (20,))]
    assert held == {66: "ambiguous_client_route"}


def test_deduplicate_frontier_work_even_when_there_are_client_steps():
    """Count a pending chain once and keep disconnected missions visible."""

    pending = [
        {"mission_id": 41, "frontier_path": [41]},
        {"mission_id": 45, "frontier_path": [45, 50, 41]},
        {"mission_id": 82, "frontier_path": []},
        {"mission_id": 83, "frontier_path": [83]},
    ]
    assert blocked_routes(pending) == {"groups": {41: 2, 83: 1}, "unresolved": [82]}


def test_linked_manual_search_with_no_recipient_uses_target(direct):
    """Avoid conflating a missing NPC position with an intentionally absent hand-in.

    Args:
        direct: Ordinary contact data to remove the recipient from.
    """
    goal = Goal(ids=[74], kind="reach", pay="local", radius=0.5)
    absent = direct | dict(
        ComitNpcDataID="-1", ComitNpcSceneID="-1", ComitPosX="-1", ComitPosY="-1", ComitPosZ="-1", TarNpcDataID0="-1"
    )
    offer = infer_offer(goal, (4, 5), absent, independent=False)
    assert offer.report_at_area and offer.reach_point == "target"
    assert not offer.open_at_delivery and not offer.open_at_npc
    for change in (
        {"ComitPosY": "0"},
        {"TarNpcDataID0": "301"},
        {"TarNpcSceneID0": "41"},
        {"TarPosY0": "-1"},
        {"TarPosX0": "inf"},
        {"TarPosZ0": "nan"},
    ):
        with pytest.raises(ValueError):
            infer_offer(goal, (4, 5), absent | change, independent=False)
    with pytest.raises(ValueError, match="waypoint objective"):
        infer_offer(goal.model_copy(update={"radius": None}), (4, 5), absent, independent=False)


def test_copy_admission_is_required_even_with_a_known_profession_column(direct):
    """Keep class restrictions and copy objectives associated with their mounted branch.

    Args:
        direct: Manual contacts in one scene.
    """
    branch = {"branch": {"column": "NextAlphaMisID0", "profession": 0}}
    goal = Goal(ids=[890], kind="clear_instance", pay="local")
    with pytest.raises(ValueError, match="missing_copy"):
        infer_offer(goal, (2, 7), direct, independent=False, conditions=branch)
    copy = {"scene_class": 19, "min_level": 1, "profession": 0, "excluded_missions": [101], "defeat_targets": [541]}
    offer = infer_offer(
        goal, (2, 7), direct, independent=False, conditions=branch | {"copy_scene": copy, "return_point": "delivery"}
    )
    assert offer.branch.profession == 0
    assert offer_action(goal, offer)["copy_scene"]["defeat_targets"] == [541]
    with pytest.raises(ValueError, match="profession_requires_copy"):
        infer_offer(Goal(ids=[890], kind="speak", pay="local"), (4, 3), direct, independent=False, conditions=branch)


def test_automatic_inspection_requires_contact_instead_of_granting_a_reward(direct):
    """Require a matched mounted target and completion trigger for a local inspection.

    Args:
        direct: Numeric contact fields for a single scene.
    """
    goal = Goal(ids=[890], kind="inspect", pay="local")
    link = {"automatic_from": [{"mission_id": 880, "column": "NextMisID0"}]}
    row = direct | {
        "AutoAccept": "1",
        "AceptNpcDataID": "-1",
        "AceptNpcSceneID": "-1",
        "AceptPosX": "-1",
        "AceptPosY": "-1",
        "AceptPosZ": "-1",
        "ComitPosY": "2",
    }
    offer = infer_offer(goal, (4, 3), row, independent=False, conditions=link)
    assert offer_action(goal, offer) == {"speak": True}
    for change in (
        {"TarNpcDataID0": "-1"},
        {"ComitPosY": "3"},
        {"AceptNpcDataID": "300"},
        {"AutoAcceptTrigerType": "3"},
    ):
        with pytest.raises(ValueError):
            infer_offer(goal, (4, 3), row | change, independent=False, conditions=link)
    with pytest.raises(ValueError):
        infer_offer(goal, (4, 3), direct, independent=True)


@pytest.mark.parametrize("profession", [0, 7])
def test_report_transfer_preserves_branch_and_mounted_script(direct, profession):
    """Reuse the private report script only for an exact profession handoff.

    Args:
        direct: Two ordinary NPC contacts.
        profession: Mounted profession, including the zero identifier.
    """
    goal = Goal(ids=[890], kind="speak", pay="local")
    branch = {"column": "NextHeroMisID0", "profession": profession}
    graph = {40: (False, {branch["column"]: 890}, (2, 5)), 890: (False, {}, (2, 3))}
    request = direct | {"ScriptID": "200", "AceptNpcSceneID": "6"}
    policy = Admissions(professions={branch["column"]: profession}, transfer_after_report=True)
    steps = {40: {"ScriptID": "200"}, 890: request}
    entrance = resolve_routes(graph, {890: request}, policy, {40}, steps=steps)[890]
    assert entrance.fields == {"branch": branch, "script_id": 200}
    offer = infer_offer(goal, (2, 3), request, independent=False, conditions=entrance.fields)
    assert offer_action(goal, offer) == {"speak": True}
    assert offer.script_id == 200 and offer.branch.profession == profession
    for change in ({"AceptNpcSceneID": "40"}, {"ScriptID": "201"}, {"EventTriggerID": "91"}, {"LogicID1": "301"}):
        with pytest.raises(ValueError):
            infer_offer(goal, (2, 3), request | change, independent=False, conditions=entrance.fields)
    for gate, source in [
        (policy, {"ScriptID": "201"}),
        (policy.model_copy(update={"transfer_after_report": False}), steps[40]),
    ]:
        route = resolve_routes(graph, {890: request}, gate, {40}, steps=steps | {40: source})[890]
        assert "script_id" not in route.fields


def test_travel_with_reporter_requires_one_manual_intercity_talk(direct):
    """Infer an authored transfer only when the same NPC escorts the role.

    Args:
        direct: A direct manual conversation between two ordinary contacts.
    """
    goal = Goal(ids=[21], kind="speak", pay="local")
    graph = {20: (False, {"NextMisID0": 21}, (3, 3)), 21: (False, {}, (3, 3))}
    row = direct | {"ComitNpcSceneID": "70", "TarNpcSceneID0": "70", "ComitNpcDataID": "300", "TarNpcDataID0": "300"}
    policy = Admissions(travel_with_reporter=True)
    route = resolve_routes(graph, {21: row}, policy, {20})[21]
    assert route.fields == {"public_transfer": True}
    offer = infer_offer(goal, (3, 3), row, independent=False, conditions=route.fields)
    assert offer.public_transfer
    assert offer_action(goal, offer) == {"speak": True}
    with pytest.raises(ValueError, match="transfer"):
        infer_offer(goal, (3, 3), row, independent=False)
    for conflict in (
        {"ComitNpcDataID": "301"},
        {"TarNpcSceneID0": "40"},
        {"AutoAccept": "1"},
        {"ScriptID": "4"},
        {"EventTriggerID": "21"},
    ):
        changed = row | conflict
        route = resolve_routes(graph, {21: changed}, policy, {20})[21]
        assert not route.fields.get("public_transfer")


def test_automatic_private_survey_requires_a_single_plain_followup(direct):
    """Infer a one-point survey only from a plain automatic private walk."""
    goal = Goal(ids=[890], kind="survey", pay="local", radius=0.5)
    fields = direct | {
        f"{prefix}{suffix}": "-1"
        for prefix in ("Acept", "Comit")
        for suffix in ("NpcDataID", "NpcSceneID", "PosX", "PosY", "PosZ")
    }
    fields.update(AutoAccept="1", AutoComit="1", IsCanAbandon="0", TarNpcDataID0="-1")
    route = {"automatic_from": [{"mission_id": 889, "column": "NextMisID0"}]}
    offer = infer_offer(goal, (2, 5), fields, independent=False, conditions=route)
    assert offer.turn_in_on_move and not offer.accept_in_arrival and offer.automatic_from[0].mission_id == 889
    assert offer_action(goal, offer) == {"reach": {"point": "target", "radius": 0.5, "requires_interaction": False}}
    for edit in (
        {"AutoAccept": "0"},
        {"AutoComit": "0"},
        {"AutoAcceptTrigerType": "3"},
        {"IsCanAbandon": "1"},
        {"EventTriggerID": "890"},
        {"ScriptID": "77"},
        {"LogicID1": "8"},
        {"ComitNpcSceneID": "40"},
        {"AceptPosX": "0"},
        {"TarNpcDataID0": "42"},
        {"TarNpcSceneID0": "-1"},
        {"TarPosIsFly0": "1"},
    ):
        with pytest.raises(ValueError):
            infer_offer(goal, (2, 5), fields | edit, independent=False, conditions=route)
    for bad_route in (
        {},
        {"automatic_from": [{"mission_id": 889, "column": "NextMisID1"}]},
        {"automatic_from": [{"mission_id": 889, "column": "NextMisID0"}, {"mission_id": 888, "column": "NextMisID0"}]},
        route | {"client_steps": [888]},
    ):
        with pytest.raises(ValueError):
            infer_offer(goal, (2, 5), fields, independent=False, conditions=bad_route)
    with pytest.raises(ValueError):
        infer_offer(goal, (2, 5), fields, independent=True, conditions=route)


def test_private_survey_walk_checks_movement_and_records_endpoint(monkeypatch):
    """Do not treat an automatic survey as a free reward at its predecessor."""
    from types import SimpleNamespace

    import compile_quest_batches as batch

    point = batch.MissionArea((3.0, 2.0, 5.0), 0.5)
    mission = SimpleNamespace(
        npc=None,
        turn_in_npc=None,
        action=point,
        visit_before_speech=None,
        copy_scene=None,
        pickup_prerequisite=None,
        turn_in_on_move=True,
    )
    calls = []

    def plan(scene, start, area, *, require_step=False, pickup=False):
        """Return the survey point only after requiring an actual movement."""
        calls.append((start, area, require_step, pickup))
        return [point.position]

    monkeypatch.setattr(batch, "route_to", plan)
    start = (0.0, 2.0, 0.0)
    assert batch.walk(None, mission, start, "survey") == point.position
    assert calls == [(start, point, True, False)]
