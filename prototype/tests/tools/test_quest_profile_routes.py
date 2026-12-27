"""Exercise mounted route evidence without mixing saved facts or scene assignments."""

from dataclasses import replace
from struct import pack

import pytest
from quest_profile_balance import profile_balance
from quest_profile_routes import (
    changed_rules,
    dependent_missions,
    guild_base_route,
    requirements,
    trace_route,
    walk_public_path,
)

from pwm.config.quests import CharacterObjective, CommissionEncounter, HomeObjective
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN
from pwm.game.global_game import Scene
from pwm.game.global_missions import (
    LegacyAdmission,
    MissionArea,
    MissionClientAccept,
    MissionCopyEvent,
    MissionCopyScene,
    MissionNpc,
    MissionProfile,
)
from pwm.game.navigation import PoleGrid

CITY = Scene(11, (0.25, 2.5, 0.25))
SHORE = Scene(38, (0.25, 2.5, 0.25))
SCENES = {scene.class_id: scene for scene in (CITY, SHORE)}


def test_profile_route_tracks_automatic_and_client_accepts_without_a_fake_walk():
    """Automatically accepted and client-only entries retain their actual scene and mode."""
    first = MissionProfile(11, 7100, None, None, None, 2, None, auto_accept_next=7101)
    second = MissionProfile(11, 7101, None, None, None, 0, 7100)
    third = MissionProfile(38, 7102, None, None, None, 10, 7101, client_accept=MissionClientAccept(71020, 1, 0))
    quests = {q.mission_id: q for q in (first, second, third)}
    trace = trace_route(quests, SCENES, (7100, 7101, 7102), 11, {7100: COMPLETED})
    assert [row["admission"]["kind"] for row in trace["steps"]] == ["saved_completion", "automatic", "client"]
    assert trace["steps"][1]["admission"]["mission_id"] == 7100
    assert trace["first_unverified"] == {
        "mission_id": 7102,
        "reason": "public_transfer_unverified",
        "from_scene": 11,
        "to_scene": 38,
    }


@pytest.mark.parametrize("stage", [ACCEPTED, COMPLETED])
def test_old_report_uses_the_recipient_kept_by_the_save(stage):
    """Keep the original contact and validate its floor until the new prerequisite is paid."""
    old = MissionNpc(900, 11, MissionArea(CITY.spawn, 0.8))
    new = MissionNpc(901, 38, MissionArea(SHORE.spawn, 0.8))
    quest = MissionProfile(
        38, 7100, new, new, new.area, 2, 7101, speak=True, legacy_admission=LegacyAdmission(7102, old)
    )
    saved = {7100: stage, 7102: TURNED_IN}
    floor = pack("<IBBHH", 0, 1, 0, 250, 200)
    grid = PoleGrid(pack("<4sI4fii", b"POLE", 2, 0.5, 2.0, 0.5, 10.0, 4, 1) + floor * 4)
    origin = Scene(11, CITY.spawn, ground=grid, require_ground_contact=True)
    trace = trace_route({7100: quest}, {**SCENES, 11: origin}, (7100,), 11, saved, terrain_limit=8)
    assert trace["first_unverified"] is None
    step = trace["steps"][0]
    assert step["public_route"] == [11]
    assert step["report_scene"] == step["objective_scene"] == 11
    assert step["report_npc_data_id"] == 900
    assert step["terrain"]["status"] == "checked_walk"

    for stages in ({7102: TURNED_IN}, {**saved, 7101: TURNED_IN}):
        current = trace_route({7100: quest}, SCENES, (7100,), 38, stages)["steps"][0]
        assert current["report_scene"] == 38
        assert current["report_npc_data_id"] == 901


def test_chosen_report_uses_the_menu_contact_instead_of_the_ordinary_recipient():
    """Follow a new answer or its pending receipt without switching back to the main map."""
    menu = MissionNpc(904, 38, MissionArea(SHORE.spawn, 0.8))
    ordinary = MissionNpc(903, 11, MissionArea(CITY.spawn, 0.8))
    source = MissionProfile(38, 7100, menu, menu, menu.area, 0, None, choice=(7101, 7102))
    answer = MissionProfile(
        11,
        7101,
        ordinary,
        ordinary,
        ordinary.area,
        2,
        None,
        speak=True,
        choice_prerequisite=7100,
        choice_alternative=True,
    )
    quests = {7100: source, 7101: answer, 7102: replace(answer, mission_id=7102)}
    chosen = trace_route(quests, SCENES, (7100, 7101), 38, {})
    pending = trace_route(quests, SCENES, (7101,), 38, {7100: TURNED_IN, 7101: ACCEPTED}, selections={7100: 7101})
    for trace in (chosen, pending):
        assert trace["first_unverified"] is None
        assert trace["steps"][-1]["report_npc_data_id"] == 904
        assert trace["steps"][-1]["report_scene"] == 38
    separate = trace_route(quests, SCENES, (7101,), 11, {})
    assert separate["steps"][0]["report_npc_data_id"] == 903


def test_paired_mission_witness_names_the_other_active_role():
    """An eligible saved role alone cannot stand in for its simultaneous companion."""
    one = MissionProfile(11, 7100, None, None, None, 2, None, paired_mission_id=7101)
    other = replace(one, mission_id=7101, paired_mission_id=7100)
    evidence = trace_route({7100: one, 7101: other}, SCENES, (7100,), 11, {7100: ACCEPTED, 7101: ACCEPTED})
    requirement = evidence["steps"][0]["requirements"][0]
    assert requirement == {"kind": "other_active_role", "mission_id": 7101, "stage": ACCEPTED}


def test_changed_rules_marks_effective_npc_contact_and_roster_binding():
    """See mounted differences even when the ordinary mission ID is unchanged."""
    quest = MissionProfile(11, 7100, MissionNpc(900, 11, None), None, None, 0, None)
    other = MissionProfile(11, 7101, None, None, None, 0, None)
    before = {7100: quest, 7101: other}
    after = {7100: replace(quest, npc=MissionNpc(901, 11, None)), 7101: other}
    old_targets = {7101: [{"hp": 20}]}
    new_targets = {7101: [{"hp": 60}]}
    changes = changed_rules(before, after, before_targets=old_targets, after_targets=new_targets)
    assert changes == {7100: ["mission_rule"], 7101: ["combat"]}


def test_a_followup_still_active_can_block_an_independent_report():
    """Track automatically enrolled work even outside the selected payout path."""
    root = MissionProfile(11, 7100, None, None, None, 2, None, auto_accept_next=7101)
    automatic = MissionProfile(11, 7101, None, None, None, 0, 7100)
    target = MissionProfile(11, 7102, None, None, None, 1, 7100, excluded_missions=(7101,))
    missions = {q.mission_id: q for q in (root, automatic, target)}
    trace = trace_route(missions, SCENES, (7100, 7102), 11, {})
    assert trace["first_unverified"] == {
        "mission_id": 7102,
        "reason": "active_automatic_exclusion",
        "active_missions": [7101],
    }


def test_public_walk_uses_the_real_landing_floor_and_checked_route_length():
    """Follow a configured transfer and establish an actual objective position."""
    floor = pack("<IBBHH", 0, 1, 0, 250, 200)
    grid = PoleGrid(pack("<4sI4fii", b"POLE", 2, 0.5, 2.0, 0.5, 10.0, 4, 1) + floor * 4)
    one = Scene(
        11,
        (0.25, 2.5, 0.25),
        ground=grid,
        require_ground_contact=True,
        feitian_routes=(
            {
                "source": [0.75, 2.5, 0.25],
                "radius": 0.2,
                "destination_scene": 38,
                "destination": [1.25, 2.5, 0.25],
            },
        ),
    )
    two = Scene(38, (0.25, 2.5, 0.25), ground=grid, require_ground_contact=True)
    target = MissionArea((1.75, 2.5, 0.25), 0.2)
    result = walk_public_path({11: one, 38: two}, (11, 38), one.spawn, target, 8)
    assert result["status"] == "checked_walk"
    assert result["end"] == target.position
    assert result["legs"][0]["landing"] == [1.25, 2.5, 0.25]
    distant = MissionArea((10.0, 2.5, 0.25), 0.2)
    assert walk_public_path({11: one, 38: two}, (11, 38), one.spawn, distant, 1)["status"] == "walk_search_limited"


@pytest.mark.parametrize("bottom", [True, False])
def test_unswimmable_map_still_requires_a_continuous_floor_under_water(bottom):
    """Distinguish a submerged walkable floor from a water-only gap.

    Args:
        bottom: Whether the middle cell contains an actual solid layer.
    """
    header = pack("<4sI4fii", b"POLE", 2, 0.5, 2.5, 0.5, 10.0, 5, 1)
    dry = pack("<IBBHH", 0, 1, 0, 250, 200)
    submerged = pack("<IBBHHHH", 0, 1, 1, 250, 200, 400, 100)
    water = pack("<IBBHH", 0, 0, 1, 400, 100)
    grid = PoleGrid(header + dry + submerged + (submerged if bottom else water) + submerged + dry)
    start, end = (0.25, 2.5, 0.25), (2.25, 2.5, 0.25)
    scene = Scene(213, start, ground=grid, require_ground_contact=True)
    target = MissionArea(end, 0.1)
    assert not scene.allow_pole_swim
    proof = walk_public_path({213: scene}, (213,), start, target, 64)
    if not bottom:
        assert proof["status"] == "walk_search_limited"
        return
    assert proof["status"] == "checked_walk"
    assert grid.in_water((1.25, 2.5, 0.25))
    points = [start, *proof["waypoints"]]
    assert all(scene.accepts_move(a, b) for a, b in zip(points[:-1], points[1:], strict=True))
    assert scene.reaches_objective(points[-1], target)


@pytest.fixture
def island_routes():
    """Mount a direct northern landing and a southern one reached through a third public map."""
    flat = pack("<IBBHH", 0, 1, 0, 250, 200)
    cliff = pack("<IBBHH", 0, 1, 0, 750, 200)
    floor = pack("<4sI4fii", b"POLE", 2, 0.5, 2.5, 0.5, 10.0, 5, 1)
    land = PoleGrid(floor + flat * 5)
    split = PoleGrid(floor + flat * 2 + cliff + flat * 2)
    north, south = (0.25, 2.5, 0.25), (2.25, 2.5, 0.25)
    north_gate = {"source": list(north), "radius": 0.2, "destination_scene": 213, "destination": list(north)}
    relay = dict(north_gate, destination_scene=11)
    island = Scene(
        213,
        north,
        ground=split,
        require_ground_contact=True,
        feitian_routes=(dict(relay, destination_scene=6), dict(relay, source=list(south))),
    )
    city = Scene(6, north, ground=land, require_ground_contact=True, feitian_routes=(north_gate, relay))
    bridge = Scene(
        11,
        north,
        ground=land,
        require_ground_contact=True,
        feitian_routes=(dict(north_gate, destination=list(south)), dict(relay, destination_scene=6)),
    )
    return {scene.class_id: scene for scene in (city, island, bridge)}


@pytest.mark.parametrize(("origin", "route"), [(6, [6, 11, 213]), (213, [213, 6, 11, 213])])
@pytest.mark.parametrize("contact", ["npc", "objective"])
def test_profile_uses_a_checked_detour_for_an_isolated_landing(island_routes, origin, route, contact):
    """Use a different landing for a grounded contact or an automatic photo on the isolated shore."""
    area = MissionArea((1.75, 2.5, 0.25), 0.2)
    npc = MissionNpc(6919, 213, area) if contact == "npc" else None
    quest = MissionProfile(213, 4226, npc, None, None if npc else area, 0, None)
    stages = {} if npc else {4226: ACCEPTED}
    paths = {}
    trace = trace_route({4226: quest}, island_routes, [4226], origin, stages, routes=paths, terrain_limit=32)
    assert trace["first_unverified"] is None
    (row,) = trace["steps"]
    assert row["public_route"] == route
    assert row["terrain"]["end"] == area.position
    assert row["terrain"]["entrance"]["legs"][-1]["landing"] == [2.25, 2.5, 0.25]
    assert paths[origin, 213] == ((6, 213) if origin == 6 else (213,))


def test_profile_requires_access_to_the_marker_before_any_public_detour(island_routes):
    """The direct exit is on the other shore, so walk to the local outbound marker."""
    actor = MissionNpc(9014, 6, MissionArea(CITY.spawn, 0.2))
    quest = MissionProfile(6, 4232, actor, actor, None, 1, 4230)
    position = (2.25, 2.5, 0.25)
    trace = trace_route(
        {4232: quest},
        island_routes,
        [4232],
        213,
        {},
        position=position,
        terrain_limit=32,
    )
    assert trace["first_unverified"] is None
    assert trace["steps"][0]["public_route"] == [213, 11, 6]
    island_routes[213] = replace(island_routes[213], feitian_routes=island_routes[213].feitian_routes[:1])
    blocked = trace_route(
        {4232: quest},
        island_routes,
        [4232],
        213,
        {},
        position=position,
        terrain_limit=32,
    )
    assert blocked["first_unverified"] == {"mission_id": 4232, "reason": "walk_search_limited"}


def test_different_landing_needs_real_public_routes_and_ground(island_routes):
    """Do not use a disconnected exit, invalid landing or personal copy as a public bridge."""
    actor = MissionNpc(6919, 213, MissionArea((1.75, 2.5, 0.25), 0.2))
    quest = MissionProfile(213, 4344, actor, None, None, 1, 4343)
    bridge = island_routes[11]
    for unusable in (
        replace(bridge, feitian_routes=()),
        replace(bridge, feitian_routes=(replace(bridge.feitian_routes[0], destination=(2.25, 9.0, 0.25)),)),
        replace(bridge, feitian_routes=(), arrival_only=True, exit_to=6, exit_position=CITY.spawn),
    ):
        trace = trace_route({4344: quest}, island_routes | {11: unusable}, [4344], 6, {}, terrain_limit=32)
        assert trace["first_unverified"] == {"mission_id": 4344, "reason": "walk_search_limited"}


def test_changed_predecessor_covers_unchanged_follow_ups_and_route_exclusions():
    """Find regressions in unchanged descendants through either mounted graph."""

    def mission(key, prerequisite_id=None, **options):
        """Mount a named step in either version of the Home family."""
        return MissionProfile(11, key, None, None, None, 0, prerequisite_id, **options)

    trial = mission(5577)
    pickup = mission(5578, prerequisite_id=5577)
    visit = mission(5579, prerequisite_id=5578, auto_accept_next=5558)
    facility = mission(5558)
    incompatible = mission(8777, excluded_missions=(5558,))
    ordinary = {row.mission_id: row for row in (trial, pickup, visit, facility, incompatible, mission(7345))}
    retired_branch = {8778: mission(8778, prerequisite_id=5558)}
    assert dependent_missions((ordinary | retired_branch, ordinary), {5577}) == {5558, 5578, 5579, 8777, 8778}


def test_home_visit_moves_the_report_and_automatic_followup_to_the_house():
    """Track the native private entrance when the first visit has a public issuer."""
    house = Scene(87, CITY.spawn, exit_to=11, exit_position=CITY.spawn)
    initial = MissionProfile(
        11,
        5579,
        MissionNpc(3545, 11, None),
        None,
        None,
        0,
        None,
        home_objective=HomeObjective(operation="visit_self"),
        auto_accept_next=5558,
    )
    lesson = MissionProfile(
        87,
        5558,
        None,
        None,
        None,
        0,
        5579,
        home_objective=HomeObjective(operation="unlock", target=2),
    )
    next_city = MissionProfile(11, 5559, None, None, None, 0, 5558)
    quests = {row.mission_id: row for row in (initial, lesson, next_city)}
    route = trace_route(quests, SCENES | {87: house}, (5579, 5558, 5559), 11, {}, home_class_id=87)
    visit, work, returned = route["steps"]
    assert route["first_unverified"] is None
    assert visit["objective_scene"] == 87 and visit["report_scene"] == 87
    assert visit["requirements"] == [{"kind": "home_operation", "operation": "visit_self"}]
    assert work["admission"]["kind"] == "automatic" and work["public_route"] == [87]
    assert returned["departure"] == {"kind": "home_exit", "scene_class": 11}


@pytest.fixture
def arrival_rooms():
    """Mount a public landing and a private destination on checked terrain."""
    tile = pack("<IBBHH", 0, 1, 0, 250, 200)
    grid = PoleGrid(pack("<4sI4fii", b"POLE", 2, 0.5, 2.0, 0.5, 10.0, 4, 1) + tile * 4)
    source = Scene(11, CITY.spawn, ground=grid, require_ground_contact=True)
    room = Scene(
        45,
        (1.75, 2.5, 0.25),
        ground=grid,
        require_ground_contact=True,
        exit_to=11,
        exit_position=(0.75, 2.5, 0.25),
        arrival_only=True,
    )
    return {11: source, 45: room}


@pytest.mark.parametrize("stations", [False, True])
def test_paid_arrival_keeps_the_role_inside_until_an_explicit_exit(arrival_rooms, stations):
    """Automatic station receipts and immediate arrivals both precede the private objective."""
    gate = MissionNpc(900, 11, MissionArea(CITY.spawn, 0.2))
    arrival = MissionProfile(
        11,
        801,
        gate,
        gate if stations else None,
        None,
        1,
        None,
        arrival_scene=45,
        auto_accept_next=802,
        auto_report_stations=stations,
    )
    objective = MissionProfile(45, 802, None, None, None, 2, 801, turn_in_on_defeat=True)
    exit_task = MissionProfile(11, 803, None, None, None, 2, 802)
    quests = {q.mission_id: q for q in (arrival, objective, exit_task)}
    trace = trace_route(quests, arrival_rooms, tuple(quests), 11, {}, terrain_limit=8)
    entered, during, after = trace["steps"]
    assert trace["first_unverified"] is None
    assert entered["report_scene"] == 45 and "report_npc_data_id" not in entered
    assert entered["terrain"]["end"] == arrival_rooms[45].spawn
    assert during["public_route"] == [45] and during["terrain"]["end"] == arrival_rooms[45].spawn
    assert after["departure"] == {"kind": "arrival_exit", "scene_class": 11}
    assert after["terrain"]["end"] == arrival_rooms[45].exit_position


def test_arrival_dialogue_starts_at_the_private_spawn_and_saved_completion_stays_there(arrival_rooms):
    """Use the recipient's floor without re-entering from a saved in-room completion."""
    keeper = MissionNpc(918, 45, MissionArea((1.25, 2.5, 0.25), 0.2))
    gate = MissionNpc(900, 11, MissionArea(CITY.spawn, 0.2))
    quest = MissionProfile(11, 801, gate, keeper, keeper.area, 1, None, arrival_scene=45, arrival_dialogue=True)
    for origin, stages in ((11, {}), (45, {801: COMPLETED})):
        trace = trace_route({801: quest}, arrival_rooms, (801,), origin, stages, terrain_limit=8)
        row = trace["steps"][0]
        assert trace["first_unverified"] is None
        assert row["public_route"] == [origin] and row["report_npc_data_id"] == 918
        assert row["terrain"]["end"] == keeper.area.position


def test_arrival_return_to_public_contact_checks_the_landing_before_hand_in(arrival_rooms):
    """Keep the original doorway and actual exit position distinct for return reports."""
    contact = MissionNpc(900, 11, MissionArea(CITY.spawn, 0.2))
    quest = MissionProfile(11, 801, contact, contact, None, 1, None, arrival_scene=45, turn_in_on_return=True)
    trace = trace_route({801: quest}, arrival_rooms, (801,), 11, {}, terrain_limit=8)
    report = trace["steps"][0]
    assert trace["first_unverified"] is None and report["report_scene"] == 11
    assert report["terrain"]["report"]["waypoints"] == [CITY.spawn]
    assert report["terrain"]["end"] == CITY.spawn


def test_unowned_destination_still_requires_a_private_receipt(arrival_rooms):
    """A public origin alone cannot admit a role to another mission's private scene."""
    quest = MissionProfile(45, 802, None, None, None, 2, 801, turn_in_on_defeat=True)
    trace = trace_route({802: quest}, arrival_rooms, (802,), 11, {})
    assert trace["first_unverified"] == {
        "mission_id": 802,
        "reason": "public_transfer_unverified",
        "from_scene": 11,
        "to_scene": 45,
    }


def test_owned_passages_return_through_every_parent_before_the_public_walk(arrival_rooms):
    """Use each paid door in reverse order, keeping the parent's exact landing.

    Args:
        arrival_rooms: Registered first room and its grounded public exit.
    """
    outer = arrival_rooms[45]
    inner = replace(outer, class_id=46, exit_to=45, exit_position=(1.25, 2.5, 0.25))
    last = replace(outer, class_id=47, exit_to=46)
    rooms = arrival_rooms | {46: inner, 47: last}
    gate = MissionNpc(900, 11, MissionArea(CITY.spawn, 0.2))
    quests = {
        801: MissionProfile(11, 801, gate, None, None, 1, None, arrival_scene=45),
        802: MissionProfile(45, 802, None, None, None, 2, 801, arrival_route=801, enter_scene_on_turn_in=46),
        803: MissionProfile(46, 803, None, None, None, 2, 802, arrival_route=802, enter_scene_on_turn_in=47),
        804: MissionProfile(47, 804, None, None, None, 2, 803, arrival_route=803),
        805: MissionProfile(11, 805, None, None, None, 2, 804),
    }
    trace = trace_route(quests, rooms, tuple(quests), 11, {}, terrain_limit=8)
    assert trace["first_unverified"] is None
    final = trace["steps"][-1]
    assert final["departure"] == {"kind": "arrival_exit", "scene_class": 11, "via": [46, 45]}
    assert final["public_route"] == [11]
    assert final["terrain"]["end"] == outer.exit_position
    missing = trace_route(quests, rooms, (805,), 47, {804: TURNED_IN})
    assert missing["first_unverified"]["reason"] == "private_return_receipt_unverified"
    assert missing["first_unverified"]["from_scene"] == 47


def test_rejected_return_does_not_skip_an_invalid_parent_landing(arrival_rooms):
    """Keep the first broken leg visible even when the final public exit is traversable.

    Args:
        arrival_rooms: Registered first room and its grounded public exit.
    """
    outer = arrival_rooms[45]
    inner = replace(outer, class_id=46, exit_to=45, exit_position=(11.25, 2.5, 0.25))
    rooms = arrival_rooms | {46: inner}
    gate = MissionNpc(900, 11, MissionArea(CITY.spawn, 0.2))
    quests = {
        801: MissionProfile(11, 801, gate, None, None, 1, None, arrival_scene=45),
        802: MissionProfile(45, 802, None, None, None, 2, 801, arrival_route=801, enter_scene_on_turn_in=46),
        803: MissionProfile(11, 803, None, None, None, 2, 802),
    }
    trace = trace_route(quests, rooms, tuple(quests), 11, {}, terrain_limit=8)
    assert trace["first_unverified"] == {"mission_id": 803, "reason": "landing_unverified", "scene_class": 45}


def test_direct_house_objective_needs_its_public_entrance_and_permission(arrival_rooms):
    """Trace the portal to a home without granting an owned house or an invitation."""
    start = arrival_rooms[11]
    gate = Scene(38, start.spawn, ground=start.ground, require_ground_contact=True)
    home = Scene(87, start.spawn, exit_to=38, exit_position=start.spawn)
    linked = replace(
        start,
        feitian_routes=(
            {
                "source": [0.75, 2.5, 0.25],
                "radius": 0.2,
                "destination_scene": 38,
                "destination": [1.25, 2.5, 0.25],
            },
        ),
    )
    visit = MissionProfile(87, 5570, None, None, None, 2, None, home_objective=HomeObjective(operation="visit_guest"))
    after = MissionProfile(38, 5580, None, None, None, 2, 5570)
    quests = {5570: visit, 5580: after}
    scenes = {11: linked, 38: gate, 87: home}
    trace = trace_route(quests, scenes, (5570, 5580), 11, {}, terrain_limit=8, home_class_id=87)
    assert trace["first_unverified"] is None
    work, done = trace["steps"]
    assert work["entry"]["kind"] == "home"
    assert work["entry"]["public_route"] == [11, 38]
    assert work["entry"]["approach"]["end"] == (1.25, 2.5, 0.25)
    assert {"kind": "authorized_home_access"} in work["requirements"]
    assert {"kind": "home_operation", "operation": "visit_guest"} in work["requirements"]
    assert done["departure"] == {"kind": "home_exit", "scene_class": 38}
    blocked = trace_route(quests, scenes | {11: start}, (5570,), 11, {}, home_class_id=87)
    assert blocked["first_unverified"]["reason"] == "home_entry_receipt_unverified"


def guild_scenes(arrival_rooms):
    """Add the guild's own base and a separate commission entrance to checked terrain.

    Args:
        arrival_rooms: Fixture with a walkable public source and a private room.

    Returns:
        Scenes and a repeatable commission with a distinct issuer and entrance.
    """
    source = arrival_rooms[11]
    base = Scene(1000, source.spawn, ground=source.ground, require_ground_contact=True, exit_to=38)
    room = Scene(614, source.spawn, ground=source.ground, require_ground_contact=True, exit_to=11)
    scenes = {**arrival_rooms, 38: SHORE, 1000: base, 614: room}
    contact = MissionNpc(3373, 1000, MissionArea(source.spawn, 0.2))
    rule = CommissionEncounter(
        kind="fight",
        scene_class=614,
        entry_scene=11,
        targets=[888],
        spawn=list(room.spawn),
        entry_npc={"data_id": 20313, "position": [1.25, 2.5, 0.25], "radius": 0.2},
    )
    quest = MissionProfile(1000, 3701, contact, contact, None, 9, None, guild_commission=rule, repeat_daily=True)
    return scenes, quest


def test_guild_commission_returns_to_its_entry_then_reports_at_the_guild_base(arrival_rooms):
    """Keep the saved public origin distinct from the guild base's fallback."""
    scenes, quest = guild_scenes(arrival_rooms)
    after = MissionProfile(11, 641, None, None, None, 2, 3701)
    missions = {3701: quest, 641: after}
    guild = guild_base_route(scenes, missions, scene_players=True)
    route = trace_route(missions, scenes, (3701, 641), 11, {}, terrain_limit=8, guild=guild)
    assert route["first_unverified"] is None
    work, done = route["steps"]
    assert work["objective_scene"] == 614 and work["report_scene"] == 1000
    assert work["entry"] == {"kind": "guild_base", "source": 11, "scene_class": 1000}
    assert work["commission"]["public_route"] == [11]
    assert work["commission"]["entrance"]["end"] == (1.25, 2.5, 0.25)
    assert work["commission"]["return_scene"] == 11
    assert {"kind": "guild_membership_and_personal_participation"} in work["requirements"]
    assert done["departure"] == {"kind": "guild_exit", "scene_class": 11}
    assert done["terrain"]["end"] == (1.25, 2.5, 0.25)


def test_guild_base_needs_a_mounted_board_and_a_public_origin(arrival_rooms):
    """Do not grant transfers to a private room, a disabled base or an unknown return."""
    scenes, quest = guild_scenes(arrival_rooms)
    guide = MissionProfile(1000, 1969, None, None, None, 0, None)
    next_city = MissionProfile(11, 643, None, None, None, 2, 1969)
    missions = {3701: quest, 1969: guide, 643: next_city}
    guild = guild_base_route(scenes, missions, scene_players=True)
    assert guild_base_route(scenes, missions, scene_players=False) is None
    assert guild_base_route(scenes, {1969: guide}, scene_players=True) is None
    route = trace_route(missions, scenes, (1969, 643), 11, {}, guild=guild)
    assert route["first_unverified"] is None
    assert {"kind": "active_guild_membership"} in route["steps"][0]["requirements"]
    assert route["steps"][1]["departure"]["scene_class"] == 11
    disabled = trace_route(missions, scenes, (1969,), 11, {})
    assert disabled["first_unverified"]["reason"] == "public_transfer_unverified"
    missing = trace_route(missions, scenes, (643,), 1000, {1969: TURNED_IN}, guild=guild)
    assert missing["first_unverified"]["reason"] == "guild_origin_unverified"
    public_only = trace_route(missions, scenes, (1969,), 614, {}, guild=guild)
    assert public_only["first_unverified"]["reason"] == "public_transfer_unverified"
    blocked = trace_route(missions, scenes, (3701,), 38, {}, guild=guild)
    assert blocked["first_unverified"]["reason"] == "commission_entrance_unverified"


def test_finished_guild_commission_requires_no_second_visit_to_the_room(arrival_rooms):
    """Restore a finished commission at the board even without a route to the objective."""
    scenes, quest = guild_scenes(arrival_rooms)
    guild = guild_base_route(scenes, {3701: quest}, scene_players=True)
    value = trace_route({3701: quest}, scenes, (3701,), 38, {3701: COMPLETED}, guild=guild)
    assert value["first_unverified"] is None
    assert "commission" not in value["steps"][0]
    assert value["steps"][0]["admission"]["kind"] == "saved_completion"


def test_select_one_creation_model_for_bounded_scene_tracing():
    """Keep the other configured models outside a representative terrain replay."""
    stats = {"max_hp": 10, "max_mp": 10, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}
    options = {"creation_models": {(1, 0), (1, 1)}, "starting_stats": {"1:0": stats, "1:1": stats}}
    result = profile_balance({}, options, selected_models={"1:0"})
    assert set(result["models"]) == {"1:0"}


def test_chosen_child_admission_is_automatically_saved_with_its_parent():
    """Track the selected answer in the same journal before its report."""
    source = MissionProfile(11, 7100, None, None, None, 2, None, choice=(7101, 7102))
    first = MissionProfile(11, 7101, None, None, None, 0, 7100, choice_prerequisite=7100)
    second = replace(first, mission_id=7102)
    missions = {row.mission_id: row for row in (source, first, second)}
    trace = trace_route(missions, SCENES, (7100, 7101), 11, {})
    assert trace["steps"][0]["choice"] == {"successor": 7101, "available": [7101, 7102]}
    assert trace["steps"][1]["admission"] == {"kind": "automatic", "mission_id": 7100}
    assert trace_route(missions, SCENES, (7100,), 11, {})["steps"][0]["choice"] == {"available": [7101, 7102]}


def test_external_readiness_and_character_operation_have_independent_evidence():
    """Name what the client or server must confirm beyond an ordinary paid predecessor."""
    readiness = MissionProfile(11, 915, None, None, None, 0, None, ready_for_ascension=59)
    transfer = MissionProfile(11, 916, None, None, None, 0, None, arrival_scene=38)
    stone = MissionProfile(
        11,
        917,
        None,
        None,
        None,
        0,
        None,
        character_objective=CharacterObjective(kind="ascension", target=59, item_id=10001),
    )
    assert requirements(readiness, ACCEPTED) == [{"kind": "ascension_readiness", "level": 59}]
    assert requirements(transfer, ACCEPTED) == [{"kind": "scene_acknowledgement", "scene_class": 38}]
    assert requirements(stone, ACCEPTED) == [
        {"kind": "character_operation", "operation": "ascension", "target": 59, "item_id": 10001}
    ]


@pytest.fixture
def jade_room(arrival_rooms):
    """Provide two distinct story stations and a separate return contact."""
    source = arrival_rooms[11]
    room = replace(arrival_rooms[45], class_id=545, personal_copy=True, arrival_only=False, environment_id=1)
    first, second = (
        MissionCopyEvent((12040, b""), None, (), interaction=MissionArea(point, 0.18))
        for point in (source.spawn, room.spawn)
    )
    copy = MissionCopyScene(
        545,
        1,
        None,
        (),
        events=(first, second),
        return_position=source.spawn,
        enter_on_accept=False,
    )
    npc = MissionNpc(8792, 11, MissionArea((0.75, 2.5, 0.25), 0.18))
    quest = MissionProfile(11, 4460, npc, npc, None, 0, None, copy_scene=copy)
    return quest, {11: source, 545: room}


def test_saved_script_walks_only_pending_stations_before_return(jade_room):
    """Resume the Red Jade story from its recorded position inside the personal room."""
    quest, scenes = jade_room
    follow_up = MissionProfile(11, 4461, quest.npc, quest.npc, None, 0, 4460)
    saved = (1.25, 2.5, 0.25)
    trace = trace_route(
        {4460: quest, 4461: follow_up},
        scenes,
        [4460, 4461],
        545,
        {4460: ACCEPTED},
        terrain_limit=32,
        position=saved,
        copy_event_phases={4460: 1},
    )
    assert trace["first_unverified"] is None
    step, next_step = trace["steps"]
    assert step["public_route"] is None
    assert step["entry"] == {
        "kind": "saved_scripted_copy",
        "scene_class": 545,
        "phase": 1,
        "return_scene": 11,
        "return_position": scenes[11].spawn,
    }
    assert step["terrain"]["entrance"]["end"] == saved
    (remaining,) = step["terrain"]["copy_stations"]
    assert remaining["end"] == scenes[545].spawn
    assert step["terrain"]["report"]["end"] == quest.npc.area.position
    assert next_step["public_route"] == [11]


def test_scripted_room_resume_ignores_another_room_acceptance(jade_room):
    """Recognize the matching route even when walking is outside the report scope."""
    quest, scenes = jade_room
    other = replace(quest, mission_id=4461, copy_scene=replace(quest.copy_scene, scene_class=546))
    trace = trace_route(
        {4460: quest, 4461: other},
        scenes,
        [4460],
        545,
        {4460: ACCEPTED, 4461: ACCEPTED},
        position=(1.25, 2.5, 0.25),
        copy_event_phases={4460: 1},
    )
    assert trace["first_unverified"] is None
    (step,) = trace["steps"]
    assert step["entry"]["phase"] == 1 and step["report_scene"] == 11
    assert step["public_route"] is None and "terrain" not in step


@pytest.mark.parametrize("reason", ["ambiguous", "unsupported_position", "missing_position", "unsupported_return"])
def test_saved_script_rejects_unproven_private_routes(jade_room, reason):
    """Reject missing room ownership or terrain even when general walking is disabled."""
    quest, scenes = jade_room
    missions = {4460: quest}
    stages = {4460: ACCEPTED}
    position = (1.25, 2.5, 0.25)
    if reason == "ambiguous":
        missions[4461] = replace(quest, mission_id=4461)
        stages[4461] = ACCEPTED
    elif reason == "unsupported_position":
        position = (1.25, 10.0, 0.25)
    elif reason == "missing_position":
        position = None
    else:
        missions[4460] = replace(quest, copy_scene=replace(quest.copy_scene, return_position=(0.25, 10.0, 0.25)))
    trace = trace_route(missions, scenes, [4460], 545, stages, position=position, copy_event_phases={4460: 1})
    assert trace["first_unverified"] == {
        "mission_id": 4460,
        "reason": {
            "ambiguous": "scripted_copy_branch_unverified",
            "unsupported_position": "position_unverified",
            "missing_position": "position_unverified",
            "unsupported_return": "landing_unverified",
        }[reason],
        "scene_class": 11 if reason == "unsupported_return" else 545,
    }
    assert "entry" not in trace["steps"][0]


def test_some_other_story_receipt_is_not_a_private_passage(jade_room):
    """Leave a room witness unverified when its phase is for another assignment."""
    quest, scenes = jade_room
    other = replace(quest, mission_id=4461)
    trace = trace_route(
        {4460: quest, 4461: other},
        scenes,
        [4460],
        545,
        {4461: ACCEPTED},
        position=(1.25, 2.5, 0.25),
        copy_event_phases={4461: 1},
    )
    assert trace["first_unverified"]["reason"] == "public_transfer_unverified"
    assert "entry" not in trace["steps"][0]
