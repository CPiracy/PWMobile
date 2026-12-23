"""Prepare and reject ordinary personal defeat targets using checked numeric sources."""

import csv
import struct
from dataclasses import replace

import pytest

from pwm.config.open_defeats import OpenDefeatPolicy, defeat_catalog, plan_open_defeats
from pwm.game.global_game import Scene, SceneNpc
from pwm.game.navigation import PoleGrid

MISSION = 8120
SCENE = 820201
GIVER = 820202
TARGET = 820203
POLICY = {
    "hp": 8,
    "max_targets": 4,
    "spacing": 1.0,
    "radius": 2.0,
    "actor_base": 30_000_000,
    "mission_types": {str(MISSION): [4, 2]},
}


def write_rows(root, table, row):
    """Write agreeing synthetic numeric rows in two mounted locales.

    Args:
        root: Synthetic mounted resource directory.
        table: Name of the local test table.
        row: One complete source row including Id.
    """
    for locale in ("EN", "ES"):
        directory = root / "UpdateResPackage" / "ResData" / locale / "Table"
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / f"{table}_JD.txt").open("w", newline="") as stream:
            rows = row if isinstance(row, list) else [row]
            writer = csv.DictWriter(stream, rows[0].keys(), delimiter="\t")
            writer.writeheader()
            writer.writerows(rows)


def fixture(root, problem=None):
    """Create one ordinary mission, one monster and a checked flat scene.

    Args:
        root: Isolated mounted resource directory.
        problem: Optional corruption to one authoritative input row.

    Returns:
        Parsed runtime scene corresponding to the mounted numeric scene.
    """
    base = {
        "Id": MISSION,
        "MisType": 4,
        "LogicType": 2,
        "IsClientMis": 0,
        "NextMisID0": -1,
        "ScriptID": -1,
        "EventTriggerID": -1,
        "LogicID1": -1,
        "LogicID2": -1,
        "AutoAccept": 0,
        "AutoAcceptTrigerType": 1,
        "AutoComit": 0,
    }
    details = {
        "Id": MISSION,
        "AceptNpcSceneID": SCENE,
        "AceptNpcDataID": GIVER,
        "AceptIsFly": 0,
        "ComitNpcSceneID": SCENE,
        "ComitNpcDataID": GIVER,
        "ComitIsFly": 0,
        "ProgressText0": "{0}{1}/2",
    }
    for i in range(3):
        details.update(
            {
                f"TarNpcSceneID{i}": SCENE if i == 0 else -1,
                f"TarNpcDataID{i}": TARGET if i == 0 else -1,
                f"TarPosX{i}": 5.0 if i == 0 else -1,
                f"TarPosY{i}": 2.5 if i == 0 else -1,
                f"TarPosZ{i}": 5.0 if i == 0 else -1,
                f"TarPosIsFly{i}": 0 if i == 0 else -1,
            }
        )
    npc = {
        "Id": TARGET,
        "Level": 3,
        "ForceId": 2,
        "NpcType": 0,
        "CombatNPC": 1,
        "IsBoss": 0,
        "ScriptID": -1,
        "CombatAttrIndex": 17,
        "ReviveTime": 1000,
        "CorpseTime": 3000,
    }
    scene = {
        "Id": SCENE,
        "Type": 1,
        "CopySceneID": 0,
        "IsOriginalWorldLoad": 1,
        "IsBigWorldLoad": 0,
        "IsBattleWorldLoad": 0,
        "BlockID": 0,
        "SourceSceneClass": SCENE,
        "IsBanDamage": 0,
        "AreaType": 0,
    }
    if problem == "collect":
        base.update(MisType=2, LogicType=6, EventTriggerID=MISSION)
    elif problem == "script":
        base["ScriptID"] = 4733
    elif problem == "event":
        base["EventTriggerID"] = 7
    elif problem == "secondary":
        base["LogicID2"] = 12
    elif problem == "auto":
        base["AutoComit"] = 1
    elif problem == "type":
        base["MisType"] = 2
    elif problem == "multiple_targets":
        details["TarNpcDataID1"] = TARGET
    elif problem == "fly":
        details["TarPosIsFly0"] = 1
    elif problem == "contact":
        details["ComitNpcDataID"] = TARGET
    elif problem == "count_mismatch":
        details["ProgressText0"] = "{0}{1}/3"
    elif problem == "boss":
        npc["IsBoss"] = 1
    elif problem == "non_enemy":
        npc["ForceId"] = 1
    elif problem == "copy":
        scene["CopySceneID"] = 1
    base.update(LimitID=1, BonusID=MISSION, LogicID0=2, IsCanAbandon=1)
    parent = base | {
        "Id": 12,
        "LimitID": 12,
        "BonusID": 12,
        "LogicID0": 12,
        "MisType": 2,
        "LogicType": 3,
        "NextMisID0": MISSION,
        "ScriptID": -1,
        "EventTriggerID": -1,
        "LogicID1": -1,
        "LogicID2": -1,
        "AutoAccept": 0,
        "AutoComit": 0,
    }
    details.update(AceptPosX=1.25, AceptPosY=2.5, AceptPosZ=1.25, ComitPosX=1.25, ComitPosY=2.5, ComitPosZ=1.25)
    npc["DialogRadius"] = 1
    giver = npc | {"Id": GIVER, "ForceId": 1, "CombatNPC": 0, "DialogRadius": 2}
    for table, row in (
        ("MisBase", [parent, base]),
        ("MisDictionary", details),
        ("NpcAttr", [npc, giver]),
        ("SceneClass", scene),
    ):
        write_rows(root, table, row)
    floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 10.0, 10.0, 0.0, 20, 20) + floor * 400)
    return Scene(SCENE, (1.25, 2.5, 1.25), ground=ground, require_ground_contact=True)


def test_open_defeat_plan_has_verified_distinct_spawns(tmp_path):
    """Generate an authored pair of personal monsters, with no global shared respawn."""
    scene = fixture(tmp_path)
    policy = OpenDefeatPolicy.model_validate(POLICY)
    requests = {MISSION: ("defeat", [2])}
    result = plan_open_defeats(defeat_catalog(tmp_path, {MISSION}), {SCENE: scene}, requests, policy)[MISSION]
    assert result["reason"] == "ready"
    assert result["npc_data_id"] == TARGET
    assert result["npc_level"] == 3
    assert result["offer"]["open_defeat_type"] == [4, 2]
    assert result["offer"]["open_defeat_hp"] == 8
    spawns = result["offer"]["defeat_spawn"]
    assert len({spawn["server_id"] for spawn in spawns}) == 2
    assert len({tuple(spawn["offset"]) for spawn in spawns}) == 2
    assert all(spawn["server_id"] >= POLICY["actor_base"] for spawn in spawns)


@pytest.mark.parametrize(
    ("problem", "reason"),
    [
        ("script", "script_or_secondary_action"),
        ("event", "script_or_secondary_action"),
        ("secondary", "script_or_secondary_action"),
        ("auto", "trigger"),
        ("type", "type_pair"),
        ("multiple_targets", "target_slots"),
        ("fly", "flight"),
        ("contact", "contact_route"),
        ("count_mismatch", "count_mismatch"),
        ("boss", "non_ordinary_npc"),
        ("non_enemy", "non_ordinary_npc"),
        ("copy", "non_open_scene"),
        ("missing_count", "missing_exact_count"),
        ("limit", "target_limit"),
        ("unapproved", "unapproved_open_defeat"),
        ("encounter", "other_combat_encounter"),
        ("missing_scene", "missing_scene"),
        ("reserved_id", "actor_id_collision"),
    ],
)
def test_refuses_unverified_route_or_target(tmp_path, problem, reason):
    """Keep ambiguous, unsupported and conflicting inputs in the reporting section."""
    scene = fixture(tmp_path, problem)
    policy = dict(POLICY)
    if problem == "missing_count":
        counts = None
    elif problem == "limit":
        counts = [5]
    else:
        counts = [2]
    if problem == "unapproved":
        policy["mission_types"] = {}
    kind = "combat_encounter" if problem == "encounter" else "defeat"
    if problem == "reserved_id":
        actor_id = POLICY["actor_base"] + MISSION * 128
        scene = replace(scene, npcs=(SceneNpc(actor_id, GIVER, (1.25, 2.5, 1.25), 1, 1),))
    scenes = {} if problem == "missing_scene" else {SCENE: scene}
    result = plan_open_defeats(
        defeat_catalog(tmp_path, {MISSION}), scenes, {MISSION: (kind, counts)}, OpenDefeatPolicy.model_validate(policy)
    )[MISSION]
    assert result["reason"] == reason
    assert "offer" not in result


def test_verified_offer_compiles_exact_selected_type_and_hp(tmp_path):
    """Emit the checked spawn plan without widening the global Loot type set."""
    from compile_quest_balance import Goal, Offer, offer_action
    from prepare_quest_world import open_defeat_combat_targets

    from pwm.config.mission_rules import SERVER_ACTION_TYPES, LootAction, Rule

    scene = fixture(tmp_path)
    goal = Goal(kind="defeat", pay="hunt", ids=[MISSION], counts=[2])
    report = plan_open_defeats(
        defeat_catalog(tmp_path, {MISSION}),
        {SCENE: scene},
        {MISSION: ("defeat", [2])},
        OpenDefeatPolicy.model_validate(POLICY),
    )[MISSION]
    offer = Offer(**report["offer"], prerequisite_id=12)
    action = offer_action(goal, offer)
    loot = action["loot"]
    assert loot["open_defeat_type"] == [4, 2]
    assert loot["open_defeat_hp"] == 8
    assert (4, 2) not in SERVER_ACTION_TYPES[LootAction]
    rule = Rule(mission_id=MISSION, limit_id=1, logic_id=2, prerequisite_id=12, action=action)
    rows = open_defeat_combat_targets(tmp_path, [rule])
    assert len(rows) == 2
    assert {row["server_id"] for row in rows} == {spawn["server_id"] for spawn in loot["spawn"]}
    assert all(row["hp"] == 8 and row["scene_class"] == SCENE and row["requires_mission"] == MISSION for row in rows)
    assert all(row["experience"] == 0 and "shared_respawn_ms" not in row for row in rows)


def test_open_defeat_policy_keeps_unreached_candidate_pending(tmp_path):
    """A verified ordinary target cannot create its own route around a missing parent."""
    from compile_quest_balance import Goal
    from compile_quest_batches import infer_offer
    from quest_batch_routes import Admissions, Route, select_chains

    scene = fixture(tmp_path)
    policy = Admissions.model_validate({"open_defeats": POLICY}).open_defeats
    result = plan_open_defeats(defeat_catalog(tmp_path, {MISSION}), {SCENE: scene}, {MISSION: ("defeat", [2])}, policy)[
        MISSION
    ]
    goal = Goal(kind="defeat", pay="hunt", ids=[MISSION], counts=[2])
    row = {
        "AutoAccept": "0",
        "AutoComit": "0",
        "AutoAcceptTrigerType": "1",
        "ScriptID": "-1",
        "EventTriggerID": "-1",
        "LogicID1": "-1",
        "LogicID2": "-1",
        "AceptIsFly": "0",
        "ComitIsFly": "0",
        "TarPosIsFly0": "0",
        "AceptNpcDataID": str(GIVER),
        "ComitNpcDataID": str(GIVER),
        "AceptNpcSceneID": str(SCENE),
        "ComitNpcSceneID": str(SCENE),
        "AceptPosX": "1",
        "AceptPosZ": "1",
        "ComitPosX": "1",
        "ComitPosZ": "1",
    }
    candidate = infer_offer(goal, (4, 2), row, independent=False, conditions=result["offer"])
    assert candidate.open_defeat_type == [4, 2]
    admitted, held = select_chains(
        {MISSION: Route("catalog", (12,))}, {MISSION: candidate}, lambda *args: pytest.fail("checked a pending parent")
    )
    assert admitted == []
    assert held == {MISSION: "pending_parent"}


def test_verified_defeat_drop_counts_only_its_own_event(tmp_path):
    """Allow the explicit self event and ordinary defeat counter without a fabricated inventory item."""
    from compile_quest_balance import Goal, Offer, offer_action

    scene = fixture(tmp_path, "collect")
    policy = OpenDefeatPolicy.model_validate(POLICY | {"mission_types": {str(MISSION): [2, 6]}})
    report = plan_open_defeats(
        defeat_catalog(tmp_path, {MISSION}), {SCENE: scene}, {MISSION: ("collect_defeat_drops", [2])}, policy
    )[MISSION]
    assert report["reason"] == "ready"
    assert report["offer"]["event_id"] == MISSION
    offer = Offer(**report["offer"], prerequisite_id=12)
    action = offer_action(Goal(kind="collect_defeat_drops", pay="hunt", ids=[MISSION], counts=[2]), offer)
    assert action["loot"]["count"] == 2 and action["loot"]["per_defeat"] == 1
    assert action["loot"]["open_defeat_type"] == [2, 6]
    with pytest.raises(ValueError):
        offer_action(Goal(kind="defeat", pay="hunt", ids=[MISSION], counts=[2]), offer)


@pytest.mark.parametrize(
    ("problem", "kind", "pair"), [(None, "defeat", [4, 2]), ("collect", "collect_defeat_drops", [2, 6])]
)
def test_loads_selected_open_defeat_rule_after_its_mounted_parent(tmp_path, problem, kind, pair):
    """Round-trip an explicit candidate into ordinary runtime mission and scene profiles."""
    from compile_quest_balance import Goal, Offer, offer_action
    from prepare_quest_world import open_defeat_combat_targets

    from pwm.config.mission_rules import Rule, load_continuations
    from pwm.game.global_missions import parse_missions

    scene = fixture(tmp_path, problem)
    policy = OpenDefeatPolicy.model_validate(POLICY | {"mission_types": {str(MISSION): pair}})
    report = plan_open_defeats(defeat_catalog(tmp_path, {MISSION}), {SCENE: scene}, {MISSION: (kind, [2])}, policy)[
        MISSION
    ]
    offer = Offer(**report["offer"], correct_contact_height="both")
    action = offer_action(Goal(kind=kind, pay="hunt", ids=[MISSION], counts=[2]), offer)
    rule = Rule(
        mission_id=MISSION,
        limit_id=1,
        logic_id=2,
        action=action,
        event_id=offer.event_id,
        correct_contact_height="both",
    )
    parent = {
        "mission_id": 12,
        "scene_class": SCENE,
        "npc": None,
        "start_professions": [1],
        "turn_in_npc": {"data_id": GIVER, "position": list(scene.spawn), "radius": 2},
        "action": {"complete_on_accept": True},
    }
    scenes = {SCENE: scene}
    additions = load_continuations(
        tmp_path, {MISSION: rule}, {str(MISSION): {"experience": 1, "silver": 1}}, [parent], scenes
    )
    missions = parse_missions([parent, *additions])
    assert missions[MISSION].prerequisites == (12,)
    assert missions[MISSION].loot.personal_targets is True
    targets = open_defeat_combat_targets(tmp_path, [rule])
    assert {target["server_id"] for target in targets} == {
        actor.server_id for actor in scenes[SCENE].npcs if actor.data_id == TARGET
    }

    from unittest.mock import patch

    from pwm.api.local_world import LocalWorldServer
    from pwm.game.global_game import GlobalGameServer
    from pwm.game.global_missions import COMPLETED, TURNED_IN, mission_stage

    combat = {
        "attacks": [
            {"profession": 1, "skill_id": 42001, "min_level": 1, "damage": POLICY["hp"], "radius": 12, "cooldown_ms": 1}
        ],
        "targets": targets,
    }
    stats = {"1:0": {"max_hp": 20, "max_mp": 10, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}}
    with (
        LocalWorldServer(
            tmp_path / "open-defeats.sqlite3", port=0, accounts={"local": "local-synthetic-test-open-defeat-key"}
        ) as web,
        GlobalGameServer(
            web,
            0,
            scenes[SCENE],
            send_mask=b"synthetic",
            quest=[parent, *additions],
            combat=combat,
            starting_stats=stats,
        ) as game,
        patch("pwm.game.global_game.time_ns", return_value=1_000_000_000) as clock,
    ):
        role = game.create_role("local", "MountedDefeat", {2: 0, 3: 1}, ())["id"]
        assert game.change_mission("local", role, game.missions[12], commit=True) is not None
        assert game.change_mission("local", role, game.missions[MISSION], commit=False)
        for target in targets:
            clock.return_value += 1_000_000_000
            assert game.attack("local", role, game.scenes[SCENE], 42001, target["server_id"]) is not None
        with web.transaction() as database:
            assert mission_stage(database, role, MISSION) == COMPLETED
        assert game.change_mission("local", role, game.missions[MISSION], commit=True) is not None
        with web.transaction() as database:
            assert mission_stage(database, role, MISSION) == TURNED_IN
