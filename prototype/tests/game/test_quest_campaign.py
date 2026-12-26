"""Exercise authored crossings, witnesses and encounter prerequisites as one route."""

import tomllib
from pathlib import Path
from types import SimpleNamespace

import attach_quest_defeats as author
import pytest
import quest_campaign as campaign
import test_quest_encounter_profiles as encounters
from compile_quest_balance import BalancePlan

from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import parse_missions

author_world = encounters.author_world

CONFIG = Path(__file__).resolve().parents[2] / "config/acceptance"


@pytest.mark.parametrize(
    "route,automatic,can_walk,expected",
    [(592, True, True, True), (38, True, True, False), (592, False, True, False), (592, True, False, False)],
)
def test_letter_travel_requires_a_connected_source_and_transfer(monkeypatch, route, automatic, can_walk, expected):
    """Keep the original handover location when reading a letter without a recipient."""
    entrance, arrival = object(), (95, 298, 104)
    link = SimpleNamespace(entrance=entrance, destination=arrival, destination_scene=route)
    scene = SimpleNamespace(feitian_routes=(link,))
    handover = (108, 299, 43)
    parent = SimpleNamespace(auto_accept_next=4701 if automatic else None)
    letter = SimpleNamespace(read_message=True, prerequisites=(4629,), scene_class=11)

    def walk(source, start, target, **kwargs):
        assert source is scene and start == handover and target is entrance and kwargs["dry_only"]
        if not can_walk:
            raise AssertionError("blocked approach")
        return [arrival]

    monkeypatch.setattr(campaign, "route_to", walk)
    inputs = (4701, 592, {11: scene}, {4629: parent, 4701: letter}, {4629: (11, handover), 4701: None})
    if expected:
        assert campaign.letter_arrival(*inputs) == arrival
    else:
        with pytest.raises((ValueError, AssertionError)):
            campaign.letter_arrival(*inputs)


@pytest.fixture
def patrol(author_world, monkeypatch):
    """Provide one existing checkpoint, two witnesses and a checked departure."""
    scenes, before = author_world
    scenes[11].npcs = (
        SceneNpc(2005657, 5657, (0.0, 0.0, 0.0), 1, 1),
        SceneNpc(2006387, 6387, (4.0, 0.0, 0.0), 1, 1),
    )
    before["mission_id"] = 302
    before["turn_in_npc"]["data_id"] = 6387
    scenes[330] = type(scenes[188])(
        class_id=330,
        exit_to=11,
        arrival_only=True,
        exit_position=(4.0, 0.0, 0.0),
        spawn=(0.0, 0.0, 0.0),
        npcs=(),
        start_professions=(),
        accepts_entry_position=lambda *args: True,
        ground_profile=None,
    )
    scenes[11].accepts_entry_position = lambda *args: True
    scenes[11].ground_profile = None
    scenes[11].arrival_only = False
    scenes[11].reaches_objective = lambda a, area: a == area.position
    scenes[188].start_professions = ()
    monkeypatch.setattr(campaign, "contact_point", lambda scene, origin, npc, radius: npc.position)
    plan = BalancePlan.model_validate(tomllib.loads((CONFIG / "quest-balance.toml").read_text(encoding="utf-8")))
    rules = tomllib.loads((CONFIG / "quest-patrol.toml").read_text(encoding="utf-8"))
    route = (302, 303, 304, 305, 306, 593, 594, 992)
    graph = {k: (k in {305, 594}, {"NextMisID0": n}, None) for k, n in zip(route, route[1:])}
    graph[992] = (False, {}, None)
    targets = {306: [5643], 593: [2684], 992: [2672]}
    return before, (rules, plan, graph, {306: [1], 593: [1], 992: [1]}, scenes, parse_missions([before]), targets)


def test_patrol_can_only_pay_after_the_last_room(patrol):
    """Keep local actors, private returns and the real stone supply on a single route."""
    prior, args = patrol
    rows, actors, targets = author.build_campaign(*args)
    quests = parse_missions([prior, *rows])
    assert quests[303].turn_in_on_return and quests[303].arrival_scene == 330
    assert quests[304].speak and quests[304].npc != quests[304].turn_in_npc
    assert {k: quests[k].prerequisites for k in quests if k != 302} == {
        303: (302,),
        304: (303,),
        306: (304,),
        593: (306,),
        992: (593,),
    }
    assert [a.data_id for a in actors[188]] == [5643, 2684, 2672]
    assert all(quests[key].copy_scene.return_position == quests[key].npc.area.position for key in (306, 593, 992))
    assert [t["requires_mission"] for t in targets] == [306, 593, 992]
    assert all(quests[t["requires_mission"]].copy_scene.defeat_targets == (t["server_id"],) for t in targets)
    rewards = {r["mission_id"]: r["items"] for r in rows if "items" in r}
    assert rewards == {992: [{"item_id": 5000, "quantity": 1}, {"item_id": 5050, "quantity": 1}]}


@pytest.fixture
def field_route(patrol, monkeypatch):
    """Add an approach, a survey and a timed watch to the return from an arena."""
    before, args = patrol
    rules, _, graph, _, scenes, _, _ = args
    monkeypatch.setattr(campaign, "route_to", lambda scene, origin, area, **kwargs: [area.position])
    scenes[38] = type(scenes[11])(start_professions=(3,), npcs=())
    rules.update(
        mission_count=8,
        visitors=True,
        landmarks={
            "gate": {"city": 11, "position": [3, 0, 3]},
            "post": {"city": 11, "position": [6, 0, 2]},
        },
    )
    rules["assignments"][-1]["min_level"] = 2
    for parent, key, stops in ((992, 802, ["gate"]), (802, 5, ["post"]), (5, 2571, ["gate", "post"])):
        graph[parent][1]["NextMisID0"] = key
        graph[key] = (False, {}, None)
        rules["assignments"].append({"id": key, "city": 11, "contact": 2005657, "stops": stops, "min_level": 3})
    return before, args


def test_campaign_distinguishes_approach_interaction_and_ordered_stay(field_route):
    """Preserve different objective semantics and apply the level before admission."""
    prior, args = field_route
    rows, _, _ = author.build_campaign(*args)
    quests = parse_missions([prior, *rows])
    assert quests[992].access.min_level == quests[992].copy_scene.min_level == 2
    assert quests[992].copy_scene.allowed_professions == (3, 4)
    assert quests[802].access.min_level == 3
    assert quests[802].action.radius == 0.5 and not quests[802].requires_interaction
    assert quests[5].action.radius == 0.5 and quests[5].requires_interaction
    assert [stop.seconds for stop in quests[2571].observe_sequence] == [3, 3]
    assert [stop.position for stop in quests[2571].observe_sequence] == [(3, 0, 3), (6, 0, 2)]


@pytest.mark.parametrize("stops", [["post"], ["gate", "gate"], ["post", "missing"]])
def test_observation_rejects_missing_or_overlapping_stops(field_route, stops):
    """Reject paths that would count a single wait as two observations."""
    _, args = field_route
    args[0]["assignments"][-1]["stops"] = stops
    with pytest.raises(ValueError, match="2571"):
        author.build_campaign(*args)


def test_patrol_uses_the_mounted_target_and_unambiguous_predecessor(patrol):
    """Resolve missing identity fields from the mounted catalog on every build."""
    _, args = patrol
    _, _, graph, _, _, _, targets = args
    graph[306][1]["NextMisID1"] = 594
    graph[593][1].clear()
    targets[593] = [8801]
    rows, actors, _ = author.build_campaign(*args)
    assert next(row for row in rows if row["mission_id"] == 992)["prerequisite_id"] == 306
    assert 8801 in {a.data_id for a in actors[188]}


@pytest.mark.parametrize(
    "target,force,combat", [([-1, 2684, -1], 3, 1), ([2684, -1, -1], 1, 1), ([2684, -1, -1], 3, 0)]
)
def test_target_slot_and_actor_must_both_support_combat(tmp_path, target, force, combat):
    """Keep holes in ordered counters and refuse fights against peaceful contacts."""
    table = tmp_path / "UpdateResPackage/ResData/EN/Table"
    table.mkdir(parents=True)
    (table / "MisDictionary_JD.txt").write_text(
        "Id\tTarNpcDataID0\tTarNpcDataID1\tTarNpcDataID2\n593\t" + "\t".join(map(str, target)) + "\n", encoding="utf-8"
    )
    (table / "NpcAttr_JD.txt").write_text(f"Id\tForceId\tCombatNPC\n2684\t{force}\t{combat}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="593"):
        campaign.mounted_opponents(tmp_path, [{"id": 593, "opponents": "cdn"}])


@pytest.mark.parametrize("problem", ("parent", "not_client", "counter", "return", "cycle", "ambiguous", "target"))
def test_patrol_rejects_stale_evidence_without_installing_a_partial_route(patrol, problem):
    """Reject missing checks and keep the original map and mission set intact."""
    _, args = patrol
    rules, _, graph, totals, scenes, previous, targets = args
    if problem == "parent":
        graph[302][1].clear()
    elif problem == "not_client":
        graph[594] = (False, graph[594][1], None)
    elif problem == "counter":
        totals[593] = [3]
    elif problem == "return":
        scenes[330].exit_position = (17.0, 0.0, 0.0)
    elif problem == "ambiguous":
        graph[302][1]["NextMisID1"] = 593
    elif problem == "target":
        targets[306] = []
    else:
        graph[302][1].clear()
        graph[992][1]["NextMisID0"] = 303
    with pytest.raises(ValueError):
        author.build_campaign(*args)
    assert set(previous) == {302}
    assert not scenes[188].npcs
