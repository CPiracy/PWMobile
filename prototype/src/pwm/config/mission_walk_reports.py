"""Verify local walking objectives that finish at a distinct reporting NPC."""

import csv
import math

from pwm.config.mission_catalog import localized_rows, progress_counts
from pwm.config.mission_dialogues import additional_conversation_checks, dialogue_line_groups, dialogue_membership

PUBLIC_REPORT_WALK_TYPES = ((3, 5), (5, 5), (12, 5))


def public_report_walk_npcs(pair, row):
    """Return the exact stationary contacts of a manual or automatic walk report."""
    automatic = row["AutoAccept"] == "1"
    if (
        pair not in PUBLIC_REPORT_WALK_TYPES
        or row["AutoAccept"] not in ("0", "1")
        or row["AutoComit"] != "0"
        or row["AutoAcceptTrigerType"] not in (("1",) if automatic else ("0", "1"))
        or any(int(row[field]) not in (-1, 0) for field in ("ScriptID", "EventTriggerID", "LogicID1", "LogicID2"))
        or any(int(row[field]) != 0 for field in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"))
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


def verify_public_walk_reports(root, catalog, fields):
    """Check every selected walk's physical NPC and dialogue evidence across locales.

    Args:
        root: Mounted numeric resource root.
        catalog: Validated mission graph and type pairs.
        fields: Combined numeric source rows of selected extended reach objectives.

    Returns:
        Mission IDs whose exact contacts, counter, and dialogue have no additional action.
    """
    contacts = {
        key: npcs
        for key, row in fields.items()
        if not catalog[key][0] and (npcs := public_report_walk_npcs(catalog[key][2], row))
    }
    verified = dialogue_membership(root, contacts)
    for automatic in (False, True):
        selected = {key: contacts[key] for key in verified if (fields[key]["AutoAccept"] == "1") == automatic}
        verified -= additional_conversation_checks(root, catalog, selected, automatic=automatic).keys()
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
    for path in sorted((root / "UpdateResPackage/ResData").glob("*/Table/MisDialog_JD.txt")):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
            if not {"Id", "Content"} <= set(reader.fieldnames or ()):
                return set()
            visible.intersection_update(
                int(row["Id"])
                for row in reader
                if (row["Id"] or "").isdecimal() and (row["Content"] or "").strip() not in ("", "-1", "0")
            )
    result = set()
    for key in verified:
        npcs = contacts[key]
        giver = (0, npcs[0]) if len(npcs) == 2 else (1, -1)
        recipient = (0, npcs[-1])
        lines = [groups.get(int(refs[key][column]), ()) for column in columns]
        if all(
            speaker in (actual := {tuple(line[1:]) for line in group}) and not actual - {speaker, (1, -1)}
            for speaker, group in zip((giver, recipient, giver), lines, strict=True)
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
