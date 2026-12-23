"""Verify local walking objectives that finish at a distinct reporting NPC."""

import csv
import math

from pwm.config.mission_catalog import localized_rows, predecessor_links, progress_counts
from pwm.config.mission_dialogues import additional_conversation_checks, dialogue_line_groups, dialogue_membership
from pwm.config.mission_letters import read_letter_sources

PUBLIC_REPORT_WALK_TYPES = ((3, 5), (5, 5), (12, 5))


def public_report_walk_npcs(pair, row, *, grounded_if_unspecified=False):
    """Return the exact stationary contacts of a manual or automatic walk report."""
    automatic = row["AutoAccept"] == "1"
    if (
        pair not in PUBLIC_REPORT_WALK_TYPES
        or row["AutoAccept"] not in ("0", "1")
        or row["AutoComit"] != "0"
        or row["AutoAcceptTrigerType"] not in (("1",) if automatic else ("0", "1"))
        or any(int(row[field]) not in (-1, 0) for field in ("ScriptID", "EventTriggerID", "LogicID1", "LogicID2"))
        or any(
            int(row[field]) != (-1 if grounded_if_unspecified else 0)
            for field in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0")
        )
        or (grounded_if_unspecified and (pair != (12, 5) or not automatic))
    ):
        return None
    giver, target, report = [
        (
            int(row[f"{prefix}NpcSceneID{suffix}"]),
            int(row[f"{prefix}NpcDataID{suffix}"]),
            tuple(float(row[f"{prefix}Pos{axis}{suffix}"]) for axis in "XYZ"),
        )
        for prefix, suffix in (("Acept", ""), ("Tar", "0"), ("Comit", ""))
    ]
    if (
        report[0] <= 0
        or report[1] <= 0
        or target[0] != report[0]
        or target[1] not in (-1, report[1])
        or (target[1] > 0 and target != report)
        or any(
            not all(math.isfinite(value) and value != -1 for value in position) or position == (0, 0, 0)
            for position in (target[2], report[2])
        )
    ):
        return None
    if automatic:
        return (report[1],) if giver == (-1, -1, (-1, -1, -1)) else None
    if (
        giver[0] != report[0]
        or giver[1] <= 0
        or giver[1] == report[1]
        or not all(math.isfinite(value) and value != -1 for value in giver[2])
        or giver[2] == (0, 0, 0)
    ):
        return None
    return giver[1], report[1]


def stationary_letter_walks(root, catalog, fields, contacts, selected):
    """Verify a letter's direct successor and its stationary, mission-scoped actor.

    Args:
        root: Mounted numeric resource root.
        catalog: Validated mission graph.
        fields: Combined numeric source rows of selected reach objectives.
        contacts: Exact report NPC IDs by mission.
        selected: Authored mission IDs with otherwise valid walk shapes.

    Returns:
        Mission IDs with an exact stationary actor and active letter predecessor.
    """
    if not selected:
        return set()
    incoming = predecessor_links(catalog, selected)
    parents = {
        key: parent
        for key, sources in incoming.items()
        if len(sources) == 1
        for parent, columns in sources.items()
        if columns == ["NextMisID0"] and catalog[parent][1] == {"NextMisID0": key}
    }
    letters = read_letter_sources(root, set(parents.values()), catalog=catalog)
    directory = root / "UpdateResPackage/ResData"
    if {p.parent for p in directory.glob("*/Table/ClientNpc_JD.txt")} != {
        p.parent for p in directory.glob("*/Table/MisBase_JD.txt")
    }:
        return set()
    expected = {
        "CreateMisState": "1",
        "RemoveMisState": "4",
        "QiYuTargetID": "-1",
        "CreatType": "0",
        "NoCutOut": "0",
        "FellowDistance": "-1",
        "FellowDir": "-1",
        "ForbidSceneType0": "-1",
        "ForbidSceneType1": "-1",
        "ForbidSceneType2": "-1",
        "MinCreateDate": "-1",
        "MaxCreateDate": "-1",
    }
    placements = localized_rows(
        root,
        "ClientNpc",
        None,
        (
            "DataID",
            "FlyDataID",
            "SceneID",
            "PosX",
            "PosY",
            "PosZ",
            "FlyStat",
            "CreateMisId",
            "RemoveMisId",
            *expected,
        ),
    )
    actors = localized_rows(root, "NpcAttr", {contacts[key][-1] for key in selected}, ("DefaultSkillQueue",))
    hints = localized_rows(root, "MisDictionary", selected, ("AutoBattleAfterSearch",))
    verified = set()
    for key, parent in parents.items():
        npc = contacts[key][-1]
        if (
            letters[parent]["reason"] is not None
            or int(actors[npc]["DefaultSkillQueue"]) not in (-1, 0)
            or hints[key]["AutoBattleAfterSearch"] != "0"
        ):
            continue
        matching = [
            row for row in placements.values() if int(row["DataID"]) == npc and int(row["CreateMisId"]) == parent
        ]
        if len(matching) != 1:
            continue
        row = matching[0]
        source = fields[key]
        if (
            int(row["FlyDataID"]) != npc
            or int(row["SceneID"]) != int(source["ComitNpcSceneID"])
            or any(float(row[f"Pos{axis}"]) != float(source[f"ComitPos{axis}"]) for axis in "XYZ")
            or int(row["FlyStat"]) not in (-1, 0)
            or any(float(row[field]) != float(value) for field, value in expected.items())
        ):
            continue
        removal = int(row["RemoveMisId"])
        visited = {parent, key}
        successor = key
        while successor in catalog and set(catalog[successor][1]) == {"NextMisID0"}:
            successor = catalog[successor][1]["NextMisID0"]
            if successor in visited:
                break
            if successor == removal and successor in catalog:
                verified.add(key)
                break
            visited.add(successor)
    return verified


def verify_public_walk_reports(root, catalog, fields, *, grounded_if_unspecified=frozenset()):
    """Check every selected walk's physical NPC and dialogue evidence across locales.

    A verified stationary letter may open a passive NPC narration without an
    acceptance contact. The report still requires the exact stationary actor,
    and all dialogue lines must remain free of effects.

    Args:
        root: Mounted numeric resource root.
        catalog: Validated mission graph and type pairs.
        fields: Combined numeric source rows of selected extended reach objectives.
        grounded_if_unspecified: Authored stationary letter-walk IDs with absent flight hints.

    Returns:
        Mission IDs whose exact contacts, counter, and dialogue have no additional action.
    """
    flagged = set(grounded_if_unspecified)
    if not flagged <= fields.keys():
        raise ValueError("Grounded letter walks must be selected objectives")
    contacts = {
        key: npcs
        for key, row in fields.items()
        if not catalog[key][0]
        and (npcs := public_report_walk_npcs(catalog[key][2], row, grounded_if_unspecified=key in flagged))
    }
    stationary = stationary_letter_walks(root, catalog, fields, contacts, flagged & contacts.keys())
    contacts = {key: npcs for key, npcs in contacts.items() if key not in flagged or key in stationary}
    verified = dialogue_membership(root, contacts)
    for automatic in (False, True):
        selected = {key: contacts[key] for key in verified if (fields[key]["AutoAccept"] == "1") == automatic}
        verified -= additional_conversation_checks(
            root, catalog, selected, automatic=automatic, stationary_walks=stationary & selected.keys()
        ).keys()
    counts = progress_counts(root, verified)
    verified = {key for key in verified if counts.get(key) == [1]}
    if not verified:
        return set()
    flags = localized_rows(root, "MisBase", verified, ("RealMisId",), canonical_integers=True)
    dictionary_flags = localized_rows(
        root,
        "MisDictionary",
        verified,
        ("AceptSoundID", "ComitSoundID", "OptSoundID", "ShowPermanentEffect"),
        canonical_integers=True,
    )
    verified = {
        key
        for key in verified
        if int(flags[key]["RealMisId"]) in (-1, 0)
        and all(int(value) in (-1, 0) for value in dictionary_flags[key].values())
    }
    if not verified:
        return set()
    columns = ("AceptDesc", "ComitDesc", "OptDesc")
    refs = localized_rows(root, "MisDictionary", verified, columns, canonical_integers=True)
    groups = dialogue_line_groups(
        root, {int(value) for row in refs.values() for value in row.values() if int(value) > 0}
    )
    ids = {line[0] for lines in groups.values() for line in lines}
    effects = (
        localized_rows(
            root,
            "MisDialog",
            ids,
            ("CameraType", "LifeTime", "SoundID", "EffectID", "AnimID", "IsBlank"),
            canonical_integers=True,
        )
        if ids
        else {}
    )
    visible = set(ids)
    active_groups = set()
    for path in sorted((root / "UpdateResPackage/ResData").glob("*/Table/MisDialog_JD.txt")):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
            if not {"Id", "Content", "GroupID"} <= set(reader.fieldnames or ()):
                return set()
            rows = list(reader)
            active_groups.update(
                int(row["GroupID"])
                for row in rows
                if (row["Id"] or "").isdecimal() and (row["GroupID"] or "").isdecimal()
            )
            visible.intersection_update(
                int(row["Id"])
                for row in rows
                if (row["Id"] or "").isdecimal() and (row["Content"] or "").strip() not in ("", "-1", "0")
            )
    narrators = {}
    for key in verified & stationary:
        lines = groups.get(int(refs[key]["AceptDesc"]), ())
        actors = {int(line[2]) for line in lines if line[1] == 0 and line[2] > 0}
        if len(actors) == 1:
            narrators[key] = actors.pop()
    narrator_fields = (
        "NpcType",
        "ForceId",
        "CombatNPC",
        "IsBoss",
        "ScriptID",
        "SkillstrategyIndex",
        "DefaultSkillQueue",
    )
    narrator_rows = (
        localized_rows(root, "NpcAttr", set(narrators.values()), narrator_fields, optional=True) if narrators else {}
    )
    passive = {
        actor
        for actor, row in narrator_rows.items()
        if row["NpcType"] == "0"
        and row["ForceId"] == "1"
        and row["CombatNPC"] == "0"
        and row["IsBoss"] == "0"
        and all(int(row[field]) <= 0 for field in ("ScriptID", "SkillstrategyIndex", "DefaultSkillQueue"))
    }
    result = set()
    for key in verified:
        npcs = contacts[key]
        giver = (0, npcs[0]) if len(npcs) == 2 else (1, -1)
        recipient = (0, npcs[-1])
        accept_speaker = (0, narrators[key]) if narrators.get(key) in passive else giver
        lines = [groups.get(int(refs[key][column]), ()) for column in columns]
        if all(
            speaker in (actual := {tuple(line[1:]) for line in group})
            and not actual - {speaker, (1, -1)}
            or (key in stationary and index == 2 and not group and int(refs[key]["OptDesc"]) not in active_groups)
            for index, (speaker, group) in enumerate(zip((accept_speaker, recipient, giver), lines, strict=True))
        ) and all(
            line[0] in visible
            and int(effects[line[0]]["CameraType"]) in (0, 1)
            and int(effects[line[0]]["LifeTime"]) >= 0
            and effects[line[0]]["IsBlank"] == "0"
            and all(int(effects[line[0]][field]) in (-1, 0) for field in ("SoundID", "EffectID", "AnimID"))
            for group in lines
            for line in group
        ):
            result.add(key)
    return result
