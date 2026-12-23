"""Validate a mission report that follows a private non-paying encounter."""


def report_battle_contact(catalog, parent, step, key, previous, battle, report):
    """Match both public handoffs and a single private objective before a report.

    The server tracks one job comprising the fight and the final conversation.
    Only the report can pay. A client step cannot be used to replace a different
    server mission, a scripted objective, a route choice or a second actor.

    Args:
        catalog: Current links, local flags and numeric objective types.
        parent: Last required server mission.
        step: Non-paying private battle source.
        key: Payable dialogue immediately following the fight.
        previous: Predecessor contact fields.
        battle: Private encounter contacts, trigger and objective fields.
        report: Server report contacts, trigger and objective fields.

    Returns:
        The battle placement to use for the combined objective.

    Raises:
        ValueError: The source does not prove a continuous single-actor route.
    """
    if (
        catalog[parent][:2] != (False, {"NextMisID0": step})
        or catalog[step] != (True, {"NextMisID0": key}, (2, 7))
        or catalog[key][0]
        or catalog[key][2] != (2, 3)
        or battle["AutoAccept"] != "0"
        or battle["AutoComit"] != "0"
        or battle["AutoAcceptTrigerType"] not in ("0", "1")
        or int(battle["EventTriggerID"]) != step
        or report["AutoAccept"] != "1"
        or report["AutoComit"] != "0"
        or report["AutoAcceptTrigerType"] != "1"
        or int(report["EventTriggerID"]) > 0
        or any(int(row[f]) > 0 for row in (battle, report) for f in ("LogicID1", "LogicID2", "ScriptID"))
        or any(row[f] != "0" for row in (battle, report) for f in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"))
        or any(
            int(battle[f]) <= 0
            for f in ("AceptNpcSceneID", "AceptNpcDataID", "ComitNpcDataID", "TarNpcSceneID0", "TarNpcDataID0")
        )
        or battle["AceptNpcSceneID"] != battle["ComitNpcSceneID"]
        or battle["TarNpcSceneID0"] == battle["AceptNpcSceneID"]
    ):
        raise ValueError(f"Unverified encounter chain for mission {key}")
    for field in ("NpcDataID", "NpcSceneID", "PosX", "PosY", "PosZ"):
        if (
            float(previous["Comit" + field]) != float(battle["Acept" + field])
            or float(report["Acept" + field]) != -1
            or not float(battle["Comit" + field])
            == float(report["Comit" + field])
            == float(report["Tar" + field + "0"])
        ):
            raise ValueError(f"Discontinuous encounter contacts for mission {key}")
    return battle
