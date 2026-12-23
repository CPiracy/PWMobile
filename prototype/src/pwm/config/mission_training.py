"""Identify a profession practice run spanning a chain of client presentation steps."""

from pwm.config.mission_catalog import predecessor_links, profession_column


def training_route(catalog, key):
    """Trace a single presentation chain back to the profession choice.

    Args:
        catalog: Mounted mission links and type pairs.
        key: Server objective after the presentation.

    Returns:
        Server parent, canonical profession column and ordered client steps.

    Raises:
        ValueError: A link is ambiguous or has another objective or branch.
    """
    if key not in catalog or catalog[key][0] or catalog[key][2] != (2, 13):
        raise ValueError(f"Missing training outcome for mission {key}")
    incoming = predecessor_links(catalog, catalog)
    current, steps = key, []
    while len(incoming[current]) == 1:
        ((parent, columns),) = incoming[current].items()
        client, links, pair = catalog[parent]
        if not client:
            column = profession_column(columns)
            if column and len(steps) >= 2 and catalog[current][2] == (2, 7) and parent != key:
                return parent, column, steps[::-1]
            break
        if parent in steps or links != {"NextMisID0": current} or pair not in ((2, 7), (2, 13)):
            break
        if steps and catalog[current][2] != (2, 13):
            break
        steps.append(parent)
        current = parent
    raise ValueError(f"Incompatible training route for mission {key}")


def training_script(rows, key, steps):
    """Require one script from manual entry through automatic training progress.

    Args:
        rows: Numeric source references.
        key: Server battle outcome.
        steps: Ordered presentation-only missions.

    Returns:
        Mounted positive script identifier for the whole practice.

    Raises:
        ValueError: A trigger, script, secondary action or extra event differs.
    """
    script = int(rows[key]["ScriptID"])
    for current in [*steps, key]:
        row = rows[current]
        if (
            script <= 0
            or int(row["ScriptID"]) != script
            or int(row["AutoAccept"]) != int(current != steps[0])
            or int(row["AutoComit"]) != int(current != key)
            or any(int(row[field]) > 0 for field in ("LogicID1", "LogicID2", "EventTriggerID"))
        ):
            raise ValueError(f"Incompatible training script for mission {key}")
    return script


def training_contacts(key, rule, rows, placements, triggers):
    """Bind the practice invitation and final report to the same mounted trainer.

    Args:
        key: Authoritative server objective to complete in the battle.
        rule: Authored profession trial with a single creditable battle.
        rows: Mounted flags and script IDs.
        placements: The trial contacts, including intermediate presentation steps.
        triggers: Mounted trigger type for each step.

    Returns:
        The actual report placement extended with the trainer's entry fields.

    Raises:
        ValueError: The trainer, target, trigger or combat profile is inconsistent.
    """
    steps = rule.client_steps
    battle = rule.action.copy_scene
    entry, report = placements[steps[0]], placements[key]
    error = f"Incompatible training contacts for mission {key}"
    if (
        rule.script_id != training_script(rows, key, steps)
        or not battle.defeat_targets
        or battle.events
        or battle.enter_on_accept
        or battle.allowed_professions != (rule.branch.profession,)
        or rule.return_point != "delivery"
        or rule.mounted_target_scene is not None
        or int(report["ComitNpcDataID"]) <= 0
        or int(report["TarNpcSceneID0"]) != battle.scene_class
        or any(entry["Acept" + field] != report["Comit" + field] for field in ("NpcDataID", "NpcSceneID"))
        or any(float(entry["AceptPos" + axis]) != float(report["ComitPos" + axis]) for axis in "XZ")
    ):
        raise ValueError(error)
    for step in [*steps, key]:
        point = placements[step]
        if (
            triggers[step]["AutoAcceptTrigerType"] != "1"
            or any(int(point[name]) for name in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"))
            or int(point["TarNpcDataID0"]) > 0
            or any(point[name] != report[name] for name in ("TarNpcSceneID0", "TarPosX0", "TarPosY0", "TarPosZ0"))
            or (step != key and any(int(point["ComitNpc" + field]) > 0 for field in ("SceneID", "DataID")))
            or (step != steps[0] and any(int(point["AceptNpc" + field]) > 0 for field in ("SceneID", "DataID")))
        ):
            raise ValueError(error)
    return report | {name: value for name, value in entry.items() if name.startswith("Acept")}
