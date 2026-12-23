"""Validate the mounted actor behind an equipment lesson."""


def workshop_contact(key, rule, catalog, rows, placements, triggers):
    """Bind the preceding trainer when both ends point at that precise spot.

    Args:
        key: Server mission receiving credit for a real rank increase.
        rule: Authored rank and the preceding client step.
        catalog: Mounted mission links and type pairs.
        rows: Authoritative flags and script identifiers.
        placements: The client trainer and the server interaction areas.
        triggers: Mounted trigger type for both rows.

    Returns:
        Server placement with its missing NPC references filled.

    Raises:
        ValueError: A contact, event, script or interaction conflicts with the lesson.
    """
    error = f"Incompatible workshop contact for mission {key}"
    if not rule.client_steps:
        row, point = rows[key], placements[key]
        if (
            catalog[key][0]
            or catalog[key][2] != (2, 13)
            or rule.script_id
            or rule.event_id
            or triggers[key]["AutoAcceptTrigerType"] not in ("0", "1")
            or any(
                int(row[field]) > 0
                for field in ("ScriptID", "EventTriggerID", "LogicID1", "LogicID2", "AutoAccept", "AutoComit")
            )
            or any(int(point[field]) for field in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"))
            or any(int(point["Acept" + field]) <= 0 for field in ("NpcDataID", "NpcSceneID"))
            or any(
                float(point["Acept" + field]) != float(point["Comit" + field])
                or float(point["Tar" + field + "0"]) != -1
                for field in ("NpcDataID", "NpcSceneID", "PosX", "PosY", "PosZ")
            )
        ):
            raise ValueError(error)
        return point
    if len(rule.client_steps) != 1 or rule.event_id != key or not rule.script_id:
        raise ValueError(error)
    step = rule.client_steps[0]
    trainer, lesson = placements[step], placements[key]
    actor = trainer["TarNpcDataID0"]
    scene = trainer["TarNpcSceneID0"]
    if (
        catalog[step] != (True, {"NextMisID0": key}, (2, 13))
        or catalog[key][2] != (2, 12)
        or int(actor) <= 0
        or int(scene) <= 0
        or any(int(rows[step][field]) > 0 for field in ("ScriptID", "EventTriggerID"))
        or any(int(lesson[field]) > 0 for field in ("TarNpcDataID0", "TarNpcSceneID0"))
        or any(float(lesson[f"TarPos{axis}0"]) != -1 for axis in "XYZ")
    ):
        raise ValueError(error)
    for current in (step, key):
        row, point = rows[current], placements[current]
        if (
            triggers[current]["AutoAcceptTrigerType"] not in ("0", "1")
            or any(int(row[field]) > 0 for field in ("LogicID1", "LogicID2", "AutoAccept", "AutoComit"))
            or any(int(point[field]) for field in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"))
        ):
            raise ValueError(error)
        for prefix in ("Acept", "Comit"):
            if (
                int(point[prefix + "NpcDataID"]) > 0
                or point[prefix + "NpcSceneID"] != scene
                or any(float(point[prefix + "Pos" + axis]) != float(trainer[f"TarPos{axis}0"]) for axis in "XYZ")
            ):
                raise ValueError(error)
    return lesson | {"AceptNpcDataID": actor, "ComitNpcDataID": actor}
