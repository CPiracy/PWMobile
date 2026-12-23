"""Conservative matching of typed quest references against independent catalog evidence."""

import pytest
from audit_mission_targets import actor_evidence, quantity_evidence, slot_relation, source_placements


@pytest.mark.parametrize(
    ("field", "value", "linked"),
    [
        ("scene_comparison", "exact", True),
        ("scene_comparison", "mismatch", False),
        ("copy_comparison", "missing", False),
        ("mounted_copy_script_id", 45, False),
        ("target_scene_relation", "entry_scene", False),
        ("mounted_target", {"npc_id": 17}, False),
    ],
)
def test_link_copies_across_owners_without_generating_a_second_offer(field, value, linked):
    """Relate a client-only passage to its server continuation and the matching server encounter."""
    from audit_mission_targets import shared_copy_targets

    slot = {
        "index": 0,
        "mounted_target": {"npc_id": 44},
        "mounted_copy_script_id": 9,
        "scene_comparison": "exact",
        "copy_comparison": "exact",
        "target_scene_relation": "destination",
        "destination_scene": 80,
    }
    server = {5: {"slots": [slot]}}
    client = {2: {"slots": [slot | {"destination_scene": 81, field: value}]}}
    actors = {44: {"comparison": "exact", "attributes": {"CombatNPC": 1}}}
    graph = {
        1: (False, {"NextMisID0": 2}, (2, 5)),
        2: (True, {"NextMisID0": 3}, (2, 7)),
        3: (False, {}, (2, 3)),
        5: (False, {}, (2, 7)),
    }
    result = shared_copy_targets(server, client, actors, graph)
    if not linked:
        assert result == []
        return
    assert result == [
        {
            "actor_id": 44,
            "copy_script_id": 9,
            "members": [
                {"step_id": 2, "scene_id": 81, "slot": 0, "server_id": 3},
                {"step_id": 5, "scene_id": 80, "slot": 0, "server_id": 5},
            ],
        }
    ]
    graph[2][1]["NextMisID1"] = 5
    assert shared_copy_targets(server, client, actors, graph) == []
    graph[2][1].pop("NextMisID1")
    actors[44]["comparison"] = "mismatch"
    assert shared_copy_targets(server, client, actors, graph) == []


@pytest.mark.parametrize(
    ("typed", "mounted", "expected"),
    [
        ([81, None, 82], [81, -1, 82], "exact"),
        ([81, None, 82], [81, 82, -1], "conflict"),
        ([81, 82, None], [81, -1, -1], "partial"),
        ([81, 82, None], [-1, -1, -1], "dictionary_missing"),
        ([81, None, None], [82, -1, -1], "conflict"),
        ([None, None, None], [-1, -1, -1], "no_reference"),
    ],
)
def test_slot_agreement_preserves_positions(typed, mounted, expected):
    """Never compact gaps or turn an absent dictionary target into agreement."""
    assert slot_relation(typed, mounted) == expected


@pytest.mark.parametrize(
    ("tracker", "authored", "slots", "status"),
    [
        ([3], [3], [0], "exact"),
        ([3], None, [0], "tracker_only"),
        ([3], [2], [0], "conflict"),
        (None, [3], [0], "tracker_absent_or_ambiguous"),
        ([1, 2], [1, 2], [0, 2], "slot_count_mismatch"),
        ([500], [500], [0], "exact"),
    ],
)
def test_quantity_provenance_never_substitutes_fallback(tracker, authored, slots, status):
    """Keep displayed totals and authored assumptions separate, including gaps."""
    assert quantity_evidence(tracker, authored, slots)["agreement"] == status


def actor_rows(npc_type=0, combat=1, force=2):
    """Return primitive actor facts shared by two independent catalogs."""
    current = {
        "NpcType": npc_type,
        "CombatNPC": combat,
        "ForceId": force,
        "Level": 3,
        "CorpseTime": 2000,
        "AttackFlyDistance": 0,
        "DialogRadius": 2.0,
        "IsBoss": 0,
        "ScriptID": -1,
        "CombatAttrIndex": 8,
        "ReviveTime": 1000,
    }
    common = {
        f"m_{key}": value
        for key, value in current.items()
        if key not in ("IsBoss", "ScriptID", "CombatAttrIndex", "ReviveTime")
    }
    return common, current


@pytest.mark.parametrize(
    ("npc_type", "combat", "force", "expected"),
    [(0, 1, 2, "ordinary_neutral"), (2, 1, 2, "boss"), (0, 0, 2, "noncombat"), (0, 1, 3, "other_combat")],
)
def test_actor_classification_never_promotes_special_targets(npc_type, combat, force, expected):
    """Classify indexed NPC shape independently of any displayed quest target."""
    source, mounted = actor_rows(npc_type, combat, force)
    assert actor_evidence(source, mounted)["kind"] == expected


def test_actor_reference_disagreement_and_absence():
    """A positive target ID is insufficient without matching physical actor evidence."""
    source, mounted = actor_rows()
    assert actor_evidence(source, mounted | {"Level": 4})["comparison"] == "mismatch"
    assert actor_evidence(None, None)["comparison"] == "missing_offline"


def test_placement_index_preserves_scene_and_deduplicates_distinct_locations():
    """Source rows at a shared coordinate cannot inflate a conservative quota proof."""

    def row(scene, position):
        return {
            "m_SceneID": scene,
            "m_DataID": 81,
            **{f"m_Pos{axis}": value for axis, value in zip("XYZ", position, strict=True)},
        }

    report = source_placements(
        {
            1: row(4, (1.0, 2.0, 3.0)),
            2: row(4, (1.0, 2.0, 3.0)),
            3: row(5, (1.0, 2.0, 3.0)),
            4: row(4, (-1.0, -1.0, -1.0)),
        },
        {81},
    )
    assert report[81][4]["unique_positions"] == 1
    assert report[81][4]["placement_ids"] == [1, 2]
    assert report[81][5]["placement_ids"] == [3]


def test_exact_reference_includes_all_successor_slots_before_using_typed_target():
    """An alternate branch disagreement prevents any dependent typed interpretation."""
    from audit_mission_targets import checked_reference

    base = {1: {"m_LogicID": [10, -1, -1], "m_NextMisID": [22, -1]}}
    mounted = {1: {"LogicID0": 10, "LogicID1": -1, "LogicID2": -1}}
    graph = {1: (False, {"NextMisID1": 22}, (2, 2))}
    assert checked_reference(1, base, mounted, graph)["comparison"] == "mismatch"
    graph[1] = (False, {"NextMisID0": 22}, (2, 2))
    assert checked_reference(1, base, mounted, graph)["comparison"] == "exact"


def test_private_copy_reference_never_becomes_an_enemy_binding():
    """A dictionary on the entry map is a contact hint, not a contradiction in the copy ID."""
    from audit_mission_targets import review_copy_slot

    source = {
        "m_SceneID": 12,
        "m_EnterSceneID": 6,
        "m_EnterNpcDataID": 9,
        "m_EnterNpcIsFly": 0,
        "m_EnterPosX": 4.0,
        "m_EnterPosY": 5.0,
        "m_EnterPosZ": 6.0,
    }
    entry = {"scene_id": 6, "npc_id": 9, "flight": 0, "position": (4.0, 5.0, 6.0)}
    result = review_copy_slot(
        0,
        123,
        source,
        entry,
        {"giver": entry},
        {
            "scenes": {12: {"comparison": "exact", "attributes": {"CopySceneID": 51}}},
            "copies": {51: {"comparison": "exact", "attributes": {"ScriptID": 99}}},
            "actors": {9: {"kind": "ordinary_neutral"}},
            "placements": {9: {6: {"unique_positions": 4}}},
        },
    )
    assert result["target_scene_relation"] == "entry_scene"
    assert result["entry_matches"] == ["giver", "target"]
    assert result["destination_scene"] == 12
    assert result["dictionary_actor_placements_in_destination"] == 0
    assert "typed_npc_id" not in result and result["mounted_copy_script_id"] == 99


@pytest.mark.parametrize(
    ("kind", "ground", "quota", "expected"),
    [
        ("ordinary_neutral", 1, 1, None),
        ("noncombat", 1, 1, "special_or_missing_actor"),
        ("ordinary_neutral", 0, 1, "insufficient_exact_ground_placements"),
        ("ordinary_neutral", 1, 500, "requires_repeatable_defeats"),
    ],
)
@pytest.mark.parametrize(
    ("logic", "table", "field"), [(2, "MisKillMonster", "m_MonsterDataID"), (6, "MisLootItem", "m_NpcDateID")]
)
def test_missing_dictionary_id_can_only_propose_independently_located_neutral_target(
    kind, ground, quota, expected, logic, table, field
):
    """The typed ID, quantity, role and physical position remain independent checks."""
    from audit_mission_targets import review_direct

    target = {"scene_id": -1, "npc_id": -1, "flight": 0, "position": None}
    contact = {"scene_id": 91, "npc_id": 33, "flight": 0, "position": (4.0, 5.0, 6.0), "matching_placement": 17}
    controls = {"ScriptID": -1, "EventTriggerID": -1, "AutoAccept": 0, "AutoComit": 0, "AutoAcceptTrigerType": 1}
    actors = {81: {"comparison": "exact", "kind": kind}, 33: {"attributes": {"ForceId": 1, "CombatNPC": 0}}}
    placements = {
        81: {
            91: {
                "unique_positions": 1,
                "ground_counts": {"on_surface": ground},
                "positions": [{"placement_id": 10, "position": (1.0, 2.0, 3.0)}],
            }
        }
    }
    result = review_direct(
        {"m_LogicType": logic, "m_LogicID": [101, -1, -1]},
        {
            "targets": [target, target, target],
            "controls": controls,
            "contacts": {"giver": contact, "recipient": contact},
        },
        [quota],
        [quota],
        {table: {101: {field: 81}}},
        {
            "actors": actors,
            "placements": placements,
            "scenes": {91: {"kind": "public", "attributes": {"SourceSceneClass": 91}}},
        },
    )
    assert result["reference_agreement"] == "dictionary_missing"
    assert result["quantity_kind"] == ("defeat_total" if logic == 2 else "loot_total_unverified_yield")
    assert result["slots"][0]["candidate_scene"] == 91
    assert result["eligible_for_navigation_review"] == (expected is None)
    if expected:
        assert expected in result["static_review_blockers"]


def test_unverified_base_reference_cannot_emit_source_slots():
    """The helper withholds even plausible numeric target rows when the base does not match."""
    from types import SimpleNamespace

    from audit_mission_targets import review_missions

    package = SimpleNamespace(goals={1: SimpleNamespace(kind="defeat")}, pending={})
    records = review_missions({1}, {1: {"comparison": "mismatch"}}, {}, set(), {}, package, {}, {}, {})
    assert records[1]["reason"] == "base_reference_not_verified"
    assert "slots" not in records[1]


def test_shared_numeric_columns_compare_all_localized_scalar_headers(tmp_path):
    """An extra numeric column in a different locale remains in the required comparison."""
    from audit_mission_targets import comparison_columns

    for locale, columns in (("EN", "Id\tLevel"), ("ES", "Id\tLevel\tForceId")):
        directory = tmp_path / "UpdateResPackage/ResData" / locale / "Table"
        directory.mkdir(parents=True)
        (directory / "NpcAttr_JD.txt").write_text(columns + "\n", encoding="utf-8")
    schema = """public class Tab_NpcAttr //
{
[SerializeField] private int m_Id;
[SerializeField] private int m_Level;
[SerializeField] private int m_ForceId;
[SerializeField] private int[] m_UnsupportedArray;
[SerializeField] private string m_Name;
}"""
    assert comparison_columns(tmp_path, schema, "NpcAttr", ("Level",)) == ("Level", "ForceId")


def test_integer_evidence_cannot_truncate_an_invalid_decimal():
    """Reject non-integral current values rather than rounding them into an exact reference."""
    from audit_mission_targets import numeric_comparison

    assert numeric_comparison({"m_Level": 3}, {"Level": 3.9}, ("Level",)) == ("mismatch", ["Level"])


def test_overlapping_target_slots_do_not_claim_twice_the_population():
    """Two quests progress slots sharing one actor pool cannot prove independent quota capacity."""
    from audit_mission_targets import population_review

    slot = {
        "typed_npc_id": 81,
        "candidate_scene": 4,
        "actor_kind": "ordinary_neutral",
        "unique_placements": 2,
        "ground_counts": {"on_surface": 2},
    }
    result = population_review(
        {
            "slots": [slot, slot],
            "quantity": {"agreement": "exact", "display_counts": [2, 2]},
            "reference_agreement": "exact",
        },
        {4: {"kind": "public", "attributes": {"SourceSceneClass": 4}}},
    )
    assert result == "overlapping_target_population"
