"""Check the boundary between mounted quest links and local gap rules."""

import json
import tomllib

import pytest
from compile_quest_balance import compile_balance
from test_profession_starts import add_synthetic_continuation, setup_guide_deliveries
from test_profession_starts import world as world

from pwm.config.mission_rules import Rule, authored_predecessors
from pwm.config.world import game_options
from pwm.game.global_missions import parse_missions


@pytest.mark.parametrize(
    ("dependency", "expected"),
    [
        ({"prerequisite_id": 831}, (831,)),
        ({"prerequisite_any_of": [901, 902]}, (901, 902)),
    ],
)
def test_missing_catalog_link_uses_local_requirement(world, tmp_path, dependency, expected):
    """Keep local prerequisites and exclusions through the actual mission loader.

    Args:
        world: Independent two-city catalog.
        tmp_path: Isolated scenario inputs.
        dependency: Single prerequisite or explicit alternatives.
        expected: Server-supplied prerequisite IDs.
    """
    setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71, 72]
    add_synthetic_continuation(tmp_path, 831, 7120, 980111, 980112, 3, 2.5, target_scene_id=-1)
    for path in tmp_path.rglob("MisBase_JD.txt"):
        header, *rows = [line.split("\t") for line in path.read_text().splitlines()]
        for row in rows:
            if row[0] == "831":
                row[header.index("NextMisID0")] = "-1"
            if row[0] == "7120":
                row[header.index("MisType")] = "4"
        path.write_text("\n".join("\t".join(row) for row in [header, *rows]) + "\n")
    rule = dict(
        mission_id=7120, limit_id=980111, logic_id=980112, excluded_missions=[854], action={"speak": True}, **dependency
    )
    world.game_mission_rules = tmp_path / "rule.json"
    world.game_mission_rules.write_text(json.dumps([rule]))
    _, settings = game_options(world)
    quest = parse_missions(settings["quest"])[7120]
    assert quest.prerequisites == expected
    assert tuple(quest.excluded_missions) == (854,)


@pytest.mark.parametrize(
    "change",
    [
        {"prerequisite_id": 31, "prerequisite_any_of": [30, 31]},
        {"prerequisite_id": 31, "client_steps": [45]},
        {"prerequisite_id": 31, "open_at_npc": True},
        {"prerequisite_id": 31, "excluded_missions": [31]},
        {"prerequisite_id": 32},
        {"prerequisite_any_of": [31, 31]},
        {"prerequisite_any_of": []},
        {"prerequisite_id": 99},
    ],
)
def test_gap_cannot_weaken_an_existing_route(change):
    """Reject ambiguous, missing, self-referential or contradictory local declarations.

    Args:
        change: Incompatible admission fields.
    """
    catalog = {key: (False, {}, (4, 3)) for key in (30, 31, 32)}
    with pytest.raises(ValueError):
        rule = Rule(mission_id=32, limit_id=1, logic_id=2, action={"speak": True}, **change)
        authored_predecessors(catalog, {32: rule}, {30, 31})


def test_mounted_edges_have_priority_over_local_links():
    """Refuse a stale gap declaration once a real catalog edge appears."""
    catalog = {30: (False, {"NextMisID0": 32}, (4, 3)), 31: (False, {}, (4, 3)), 32: (False, {}, (4, 3))}
    rule = Rule(mission_id=32, limit_id=1, logic_id=2, action={"speak": True}, prerequisite_id=31)
    with pytest.raises(ValueError, match="catalog"):
        authored_predecessors(catalog, {32: rule}, {30, 31})


def test_balance_preserves_class_branch_and_local_copy_conditions():
    """Use the declared encounter while checking the profession column against the source graph."""
    document = tomllib.loads("""
goals = [{kind = "clear_instance", pay = "trial", ids = [41]}]
[payouts.trial]
experience = 1
silver = 2
[offers.41]
branch = { column = "NextYaoShouMisID0", profession = 2 }
return_point = "giver"
copy_scene = { scene_class = 511, profession = 2, min_level = 1, excluded_missions = [8], defeat_targets = [99] }
""")
    report = {
        "selected": 1,
        "missions": [{"mission_id": 41, "references": {"limit_id": 42, "logic_id": 43, "bonus_id": 44}}],
        "reference_summary": {"ambiguous_limit_ids": [], "reused_bonus_ids": []},
    }
    (compiled,) = compile_balance(report, document)["rules"]
    rule = Rule.model_validate(compiled)
    catalog = {8: (False, {}, (2, 7)), 40: (False, {"NextYaoShouMisID0": 41}, (2, 3)), 41: (False, {}, (2, 7))}
    assert authored_predecessors(catalog, {41: rule}, {40}) == {41: [40]}
    assert rule.action.copy_scene.excluded_missions == [8]
    del catalog[8]
    with pytest.raises(ValueError, match="excluded"):
        authored_predecessors(catalog, {41: rule}, {40})
    document["offers"]["41"]["branch"]["profession"] = 3
    with pytest.raises(ValueError, match="profession|Profession"):
        (compiled,) = compile_balance(report, document)["rules"]
        authored_predecessors(catalog, {41: Rule.model_validate(compiled)}, {40})


def test_inactive_catalog_alternative_cannot_be_an_exclusion():
    """Reject contradictory gates even before the second parent becomes available."""
    catalog = {key: (False, {"NextMisID0": 32}, (4, 3)) for key in (30, 31)}
    catalog[32] = (False, {}, (4, 3))
    rule = Rule(
        mission_id=32,
        limit_id=1,
        logic_id=2,
        action={"speak": True},
        prerequisite_alternatives=[30, 31],
        excluded_missions=[31],
    )
    with pytest.raises(ValueError, match="excluded"):
        authored_predecessors(catalog, {32: rule}, {30})


@pytest.mark.parametrize("mounted", [True, False])
def test_alternative_unlocked_only_after_first_completion_does_not_block_loading(mounted):
    """Keep the live entrances and discard only a circular return for first-time admission."""
    catalog = {key: (False, {"NextMisID0": 32} if mounted else {}, (4, 3)) for key in (30, 31, 33)}
    catalog[32] = (False, {"NextMisID0": 33}, (4, 3))
    field = "prerequisite_alternatives" if mounted else "prerequisite_any_of"
    rule = Rule(mission_id=32, limit_id=1, logic_id=2, action={"speak": True}, **{field: [30, 31, 33]})
    followup = Rule(mission_id=33, limit_id=2, logic_id=3, action={"speak": True})

    incoming = authored_predecessors(catalog, {32: rule, 33: followup}, {30, 31})

    assert incoming == {32: [30, 31], 33: [32]}
    assert getattr(rule, field) == [30, 31, 33]


def test_invitation_cannot_return_to_a_missing_giver():
    """Validate the return selector before the loader dereferences a missing NPC."""
    with pytest.raises(ValueError, match="giver"):
        Rule(
            mission_id=41,
            limit_id=1,
            logic_id=2,
            action={
                "copy_scene": {
                    "scene_class": 511,
                    "min_level": 1,
                    "profession": 2,
                    "excluded_missions": [],
                    "defeat_targets": [99],
                }
            },
            client_accept={"logic_id": 2, "min_level": 1, "profession": 2},
            return_point="giver",
        )


def test_local_alternative_waits_for_one_supported_server_parent():
    """Keep unknown IDs and exclusions invalid even when one route is already live."""
    catalog = {key: (False, {}, (4, 3)) for key in (30, 31, 32)}
    rule = Rule(mission_id=32, limit_id=1, logic_id=2, action={"speak": True}, prerequisite_any_of=[30, 31])
    assert authored_predecessors(catalog, {32: rule}, {30}) == {32: [30]}
    assert rule.prerequisite_any_of == [30, 31]
    assert authored_predecessors(catalog, {32: rule}, {30, 31}) == {32: [30, 31]}
    with pytest.raises(ValueError, match="prerequisite"):
        authored_predecessors(catalog, {32: rule}, set())
    with pytest.raises(ValueError, match="excluded"):
        authored_predecessors(catalog, {32: rule.model_copy(update={"excluded_missions": [31]})}, {30})
    del catalog[31]
    with pytest.raises(ValueError, match="prerequisite"):
        authored_predecessors(catalog, {32: rule}, {30})


def test_duplicate_profession_slots_must_name_the_same_class_and_destination():
    """Collapse identical slots only when the explicit profession column is present."""
    branch = "NextAlphaMisID0"
    rule = Rule(
        mission_id=41,
        limit_id=42,
        logic_id=43,
        branch={"column": branch, "profession": 0},
        action={
            "copy_scene": {
                "scene_class": 511,
                "profession": 0,
                "min_level": 1,
                "excluded_missions": [],
                "defeat_targets": [99],
            }
        },
    )
    graph = {40: (False, {branch: 41, "NextAlphaMisID1": 41}, (2, 3)), 41: (False, {}, (2, 7))}
    assert authored_predecessors(graph, {41: rule}, {40}) == {41: [40]}
    for links in ({"NextAlphaMisID1": 41}, {branch: 41, "NextBetaMisID1": 41}):
        with pytest.raises(ValueError, match="branch"):
            authored_predecessors(graph | {40: (False, links, (2, 3))}, {41: rule}, {40})
