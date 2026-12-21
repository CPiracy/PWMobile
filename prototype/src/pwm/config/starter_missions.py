"""Read the starter objective and its guide from localized world resources."""

import csv
import json
from dataclasses import replace

from pwm.game.global_game import SceneNpc


def integer_rows(reader, path, label, columns):
    """Validate all requested integer cells before any row filters run.

    Args:
        reader: Tabular rows with an Id field and validated column names.
        path: Source file for diagnostics.
        label: Catalog description for diagnostics.
        columns: Mandatory integer fields other than Id.

    Yields:
        Original rows without comments and an optional first description.

    Raises:
        ValueError: A row has an invalid ID, width or integer cell.
    """
    first = True
    for row in reader:
        key = row["Id"] or ""
        if key.startswith("#"):
            continue
        if None in row or any(row[name] is None for name in columns):
            raise ValueError(f"Invalid {label} in {path}:{reader.line_num}")
        if first:
            first = False
            if all(row[name].strip() and not row[name].strip().lstrip("+-").isdecimal() for name in ("Id", *columns)):
                continue
        if not key.isdecimal():
            raise ValueError(f"Invalid {label} in {path}:{reader.line_num}")
        for name in columns:
            try:
                int(row[name])
            except ValueError:
                raise ValueError(f"Invalid {label} field {name} in {path}:{reader.line_num}") from None
        yield row


def localized_rows(root, table, keys, columns, *, optional=False, integers=False):
    """Select gameplay fields and require agreement between available languages.

    Args:
        root: Mounted resource root.
        table: JD table name without its suffix.
        keys: Row IDs referenced by the previous table, or None for all rows.
        columns: Required numeric columns, excluding the row ID.
        optional: Permit absent rows or an entirely missing field group.
        integers: Validate every row before filtering the numeric catalog.

    Returns:
        Selected numeric strings indexed by ID.

    Raises:
        ValueError: A row, column or localized copy is inconsistent.
    """
    result = None
    for path in sorted((root / "UpdateResPackage/ResData").glob(f"*/Table/{table}_JD.txt")):
        rows = {}
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, delimiter="\t")
            headers = reader.fieldnames or []
            if optional and not any(name in headers for name in columns):
                if result:
                    raise ValueError(f"Inconsistent {table} columns in {path}")
                result = {}
                continue
            if any(headers.count(name) != 1 for name in ("Id", *columns)):
                raise ValueError(f"Missing or duplicate {table} columns in {path}")
            records = integer_rows(reader, path, table, columns) if integers else reader
            for row in records:
                key = row.get("Id")
                if not key or not key.isdecimal() or (keys is not None and int(key) not in keys):
                    continue
                values = {column: row.get(column) for column in columns}
                if int(key) in rows or (not all(values.values()) and (not optional or any(values.values()))):
                    raise ValueError(f"Invalid {table} row {key} in {path}")
                rows[int(key)] = values
        if (not optional and keys is not None and rows.keys() != keys) or (result is not None and rows != result):
            raise ValueError(f"Missing or inconsistent {table} records in {path}")
        result = rows
    if optional:
        return {key: row for key, row in (result or {}).items() if all(row.values())}
    if not result:
        raise ValueError(f"Missing {table} starter data")
    return result


def starter_missions(root, profiles, rewards_path):
    """Build the supported guide objectives for every mapped profession.

    Args:
        root: Mounted resource root.
        profiles: Parsed scenes in launch order.
        rewards_path: Local fixed rewards indexed by bonus ID.

    Returns:
        Standalone starting quests and scene copies containing their guides.

    Raises:
        ValueError: A mission, reward, guide or scene is ambiguous or unsupported.
    """
    if root is None:
        raise ValueError("Starter missions require a profession CDN root")
    rewards = json.loads(rewards_path.read_text(encoding="utf-8-sig"))
    if not isinstance(rewards, dict):
        raise ValueError("Expected fixed starter rewards keyed by bonus ID")
    cities = {p.class_id: p for p in profiles if p.start_professions}
    origins = {job: city for city, p in cities.items() for job in p.start_professions}
    jobs = localized_rows(root, "ProfessionConfig_Com", origins.keys(), ("XinShouMisId",))
    ids = {int(row["XinShouMisId"]) for row in jobs.values()}
    base = localized_rows(root, "MisBase", ids, ("MisType", "LogicType", "IsClientMis", "BonusID"))
    placements = localized_rows(
        root,
        "MisDictionary",
        ids,
        (
            "ComitNpcSceneID",
            "ComitNpcDataID",
            "ComitPosX",
            "ComitPosY",
            "ComitPosZ",
            "TarNpcSceneID0",
            "TarPosX0",
            "TarPosY0",
            "TarPosZ0",
        ),
    )
    npc_ids = {int(row["ComitNpcDataID"]) for row in placements.values()}
    actors = localized_rows(root, "NpcAttr", npc_ids, ("Level", "ForceId", "DialogRadius"))
    missions = {}
    for job, city in origins.items():
        key = int(jobs[job]["XinShouMisId"])
        record, placement = base[key], placements[key]
        if (record["MisType"], record["LogicType"], record["IsClientMis"]) != ("2", "5", "0"):
            raise ValueError(f"Unsupported starter objective {key}")
        if any(int(placement[column]) != city for column in ("ComitNpcSceneID", "TarNpcSceneID0")):
            raise ValueError(f"Starter mission {key} does not belong to map {city}")
        reward = rewards.get(record["BonusID"])
        if not isinstance(reward, dict) or not {"experience", "silver"} <= reward.keys() <= {
            "experience",
            "silver",
            "skill_soul",
            "items",
        }:
            raise ValueError(f"Missing or invalid reward for starter mission {key}")
        data_id = int(placement["ComitNpcDataID"])
        npc = actors[data_id]
        location = [float(placement["ComitPos" + axis]) for axis in "XYZ"]
        target = [float(placement[f"TarPos{axis}0"]) for axis in "XYZ"]
        scene = cities[city]
        ground = scene.ground
        if ground is not None and not ground.on_surface(target):
            x, y, z = target
            heights = set(ground.surfaces_at(x, z))
            if len(heights) != 1 or not abs(y - min(heights)) <= 2 * ground.step:
                raise ValueError(f"Unreachable starter objective {key} on map {city}")
            target = list(ground.resolve_entry((x, min(heights), z)))
        guides = [actor for actor in scene.npcs if actor.data_id == data_id]
        if not guides:
            guide = SceneNpc(
                server_id=2_000_000 + data_id,
                data_id=data_id,
                position=tuple(location),
                level=int(npc["Level"]),
                force=int(npc["ForceId"]),
            )
            if any(actor.server_id == guide.server_id for actor in scene.npcs):
                raise ValueError(f"Duplicate starter guide instance on map {city}")
            cities[city] = replace(scene, npcs=(*scene.npcs, guide))
        elif len(guides) != 1 or list(guides[0].position) != location:
            raise ValueError(f"Ambiguous starter guide {data_id} on map {city}")
        mission = missions.setdefault(
            key,
            dict(
                mission_id=key,
                scene_class=city,
                start_professions=[],
                prerequisite_id=None,
                npc=None,
                turn_in_npc=dict(data_id=data_id, position=location, radius=float(npc["DialogRadius"])),
                action=dict(position=target, radius=0.5),
                **reward,
            ),
        )
        mission["start_professions"].append(job)
    return list(missions.values()), [cities.get(scene.class_id, scene) for scene in profiles]
