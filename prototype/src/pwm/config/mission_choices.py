"""Validate two-way stationary NPC choices against mounted menus and quest links."""

import csv
import math

from pwm.config.mission_catalog import predecessor_links

ATTRIBUTES = tuple(f"{side}QiYuAttr{index}" for side in ("Left", "Right") for index in range(6))
NOTICES = ("LeftNoticeStrDisticonaryId", "RightNoticeStrDictionaryId")
OPTIONS = ("OptLeftDec", "OptRightDec")
CONTACTS = (("Acept", ""), ("Comit", ""), ("Tar", "0"))


def choice_contact(row, prefix, suffix):
    """Return one exact mounted contact identity and position."""
    return (
        int(row[f"{prefix}NpcSceneID{suffix}"]),
        int(row[f"{prefix}NpcDataID{suffix}"]),
        tuple(float(row[f"{prefix}Pos{axis}{suffix}"]) for axis in "XYZ"),
    )


def ordinary_choice_fields(row, *, automatic):
    """Confirm a dialogue has no independent event, secondary goal or flight."""
    return (
        row["AutoAccept"] == str(int(automatic))
        and row["AutoComit"] == str(int(not automatic))
        and row["AutoAcceptTrigerType"] in (("1",) if automatic else ("0", "1"))
        and (not automatic or row["IsCanAbandon"] == "0")
        and all(int(row[field]) <= 0 for field in ("ScriptID", "EventTriggerID", "LogicID1", "LogicID2"))
        and all(int(row[field]) == 0 for field in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"))
    )


def choice_successors(catalog, rows, key):
    """Return ordered left and right IDs only for a complete ordinary choice group.

    Args:
        catalog: Validated mission graph and type pairs.
        rows: Merged mounted server fields, placements and triggers for the group.
        key: Proposed choice mission ID.

    Returns:
        The confirmed two successors or None for any unsupported condition.
    """
    client, links, pair = catalog[key]
    if client or pair != (4, 20) or links.keys() != {"NextMisID0", "NextMisID1"}:
        return None
    successors = links["NextMisID0"], links["NextMisID1"]
    if len(set(successors)) != 2 or not (set(successors) | {key}) <= rows.keys():
        return None
    if not ordinary_choice_fields(rows[key], automatic=False):
        return None
    source = choice_contact(rows[key], "Acept", "")
    if (
        source[0] <= 0
        or source[1] <= 0
        or not all(math.isfinite(value) for value in source[2])
        or source[2] == (-1.0, -1.0, -1.0)
        or any(choice_contact(rows[key], prefix, suffix) != source for prefix, suffix in CONTACTS)
    ):
        return None
    incoming = predecessor_links(catalog, successors)
    for index, child in enumerate(successors):
        if (
            child not in catalog
            or catalog[child][0]
            or catalog[child][2] != (4, 3)
            or incoming[child] != {key: [f"NextMisID{index}"]}
            or not ordinary_choice_fields(rows[child], automatic=True)
            or choice_contact(rows[child], "Acept", "") != (-1, -1, (-1.0, -1.0, -1.0))
            or any(choice_contact(rows[child], prefix, suffix) != source for prefix, suffix in CONTACTS[1:])
        ):
            return None
    return successors


def mounted_choice_menus(root, keys):
    """Find explicit two-option menus with no attribute or external notice effects.

    Only locales providing MisChoose are available for this table. Every such
    copy must have two distinct, nonblank options and matching inactive flags.

    Args:
        root: Mounted resource root, read-only.
        keys: Explicitly approved choice mission IDs.

    Returns:
        IDs whose menus agree in every available copy.
    """
    verified = set(keys)
    paths = sorted((root / "UpdateResPackage/ResData").glob("*/Table/MisChoose_JD.txt"))
    if not paths:
        return set()
    for path in paths:
        found = set()
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
            headers = reader.fieldnames or []
            if any(headers.count(name) != 1 for name in ("Id", *OPTIONS, *ATTRIBUTES, *NOTICES)):
                raise ValueError(f"Missing or duplicate choice menu columns in {path}")
            seen = set()
            for row in reader:
                raw = row.get("Id") or ""
                if not raw.isdecimal() or int(raw) not in keys:
                    continue
                key = int(raw)
                if key in seen or None in row or any(row[name] is None for name in (*OPTIONS, *ATTRIBUTES, *NOTICES)):
                    raise ValueError(f"Invalid choice menu row {key} in {path}")
                seen.add(key)
                labels = [row[name].strip() for name in OPTIONS]
                if (
                    all(labels)
                    and labels[0] != labels[1]
                    and all(int(row[name]) == 0 for name in ATTRIBUTES)
                    and all(int(row[name]) <= 0 for name in NOTICES)
                ):
                    found.add(key)
        verified.intersection_update(found)
    return verified


def mounted_choice_routes(root, catalog, rows, keys):
    """Require both the numeric quest group and the explicit mounted menu."""
    pairs = {
        key: successors
        for key in keys
        if key in catalog and (successors := choice_successors(catalog, rows, key)) is not None
    }
    if not pairs:
        return {}
    verified = mounted_choice_menus(root, pairs.keys())
    return {key: pairs[key] for key in verified}
