"""Recognize mounted self-events that require a normal NPC conversation."""

import math

from pwm.config.mission_catalog import localized_rows

_DIALOGUE_COLUMNS = tuple(f"MisID{index}" for index in range(1, 101))
_CONTACTS = (("Acept", ""), ("Tar", "0"), ("Comit", ""))


def dialogue_event_npc(mission_id, entry, fields):
    """Recognize the numeric shape of a manual conversation self-event.

    This only recognizes a candidate. NPC dialogue membership must also be
    confirmed in the mounted localized tables before enabling the event.

    Args:
        mission_id: Server mission with the proposed self-event.
        entry: Mounted client flag, successor links and mission type.
        fields: Validated action, trigger and contact fields for the mission.

    Returns:
        The common positive NPC data ID or None if the shape differs.
    """
    client, _, pair = entry
    if (
        client
        or pair != (2, 3)
        or int(fields["AutoAccept"]) != 0
        or int(fields["AutoComit"]) != 0
        or int(fields["AutoAcceptTrigerType"]) != 1
        or int(fields["EventTriggerID"]) != mission_id
        or any(int(fields[name]) > 0 for name in ("ScriptID", "LogicID1", "LogicID2"))
        or any(int(fields[name]) != 0 for name in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"))
    ):
        return None
    contacts = [
        (
            int(fields[f"{prefix}NpcSceneID{suffix}"]),
            int(fields[f"{prefix}NpcDataID{suffix}"]),
            tuple(float(fields[f"{prefix}Pos{axis}{suffix}"]) for axis in "XYZ"),
        )
        for prefix, suffix in _CONTACTS
    ]
    scene, npc, point = contacts[0]
    if (
        scene <= 0
        or npc <= 0
        or not all(math.isfinite(value) for value in point)
        or point == (-1.0, -1.0, -1.0)
        or any(contact != contacts[0] for contact in contacts[1:])
    ):
        return None
    return npc


def mounted_dialogue_events(root, catalog, fields, candidates):
    """Verify NPC-to-dialogue membership for all candidate self-events together.

    Read only the numeric actor and dialogue columns. Each catalog locale must
    provide the same selected records, so a missing table or conflicting
    translation cannot silently authorize a quest.

    Args:
        root: Mounted catalog root.
        catalog: Validated mission links and type pairs.
        fields: Combined numeric source, trigger and contact fields by mission.
        candidates: Explicitly selected mission IDs to verify.

    Returns:
        Mission IDs whose exact conversation shape and dialogue membership agree.

    Raises:
        ValueError: A mounted table is missing or inconsistent across locales.
    """
    contacts = {
        key: npc for key in candidates if (npc := dialogue_event_npc(key, catalog[key], fields[key])) is not None
    }
    if not contacts:
        return frozenset()
    directory = root / "UpdateResPackage/ResData"
    languages = {path.parent.parent for path in directory.glob("*/Table/MisBase_JD.txt")}
    if not languages or any(
        {path.parent.parent for path in directory.glob(f"*/Table/{table}_JD.txt")} != languages
        for table in ("MisDictionary", "NpcAttr", "NpcDialog")
    ):
        raise ValueError("Missing or inconsistent dialogue catalog languages")
    actors = localized_rows(
        root, "NpcAttr", set(contacts.values()), ("DialogID",), optional=True, canonical_integers=True
    )
    dialogue_ids = {int(row["DialogID"]) for row in actors.values() if int(row["DialogID"]) > 0}
    if not dialogue_ids:
        return frozenset()
    dialogs = localized_rows(root, "NpcDialog", dialogue_ids, _DIALOGUE_COLUMNS, optional=True, canonical_integers=True)
    return frozenset(
        key
        for key, npc in contacts.items()
        if npc in actors and str(key) in dialogs.get(int(actors[npc]["DialogID"]), {}).values()
    )
