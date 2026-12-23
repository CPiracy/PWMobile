"""Validate a mission report that follows a private non-paying encounter."""

from pwm.config.base import Model
from pwm.config.mission_access import MissionAccess
from pwm.config.profile_fields import Id


class BattleAdmission(Model):
    """Pin a hidden battle to its parent and both mounted admission references."""

    client_mission_id: Id
    limit_id: Id
    parent_mission_id: Id
    parent_limit_id: Id


def battle_admission(parent, step, rows, gate):
    """Resolve positive mounted references and a persistent parent access rule.

    Args:
        parent: Server predecessor mission ID.
        step: Hidden client battle mission ID.
        rows: Mounted admission rows indexed by mission ID.
        gate: Reviewed parent access declaration.

    Returns:
        The exact admission references and parsed parent conditions.
    Raises:
        ValueError: References or parent access are missing or unsafe to inherit.
    """
    try:
        binding = BattleAdmission(
            client_mission_id=step,
            limit_id=int(rows[step]["LimitID"]),
            parent_mission_id=parent,
            parent_limit_id=int(rows[parent]["LimitID"]),
        )
        access = MissionAccess.parse(gate, parent)
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(f"Unverified encounter admission for mission {step}") from error
    if not access or not access.professions or not gate.get("min_level") or access.excluded:
        raise ValueError(f"Unverified encounter admission for mission {step}")
    return binding, access


def verify_battle_admission(parent, step, rows, gate, rule):
    """Recheck generated admission references and access against mounted data.

    Args:
        parent: Server predecessor mission ID.
        step: Hidden client battle mission ID.
        rows: Mounted admission rows indexed by mission ID.
        gate: Reviewed parent access declaration.
        rule: Authored report rule with a private copy action.

    Raises:
        ValueError: A mounted reference or inherited career gate changed.
    """
    admission, access = battle_admission(parent, step, rows, gate)
    copy = rule.action.copy_scene
    if (
        admission != rule.battle_admission
        or copy.min_level != access.min_level
        or set(copy.allowed_professions) != set(access.professions)
    ):
        raise ValueError(f"Stale encounter admission for mission {rule.mission_id}")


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
