"""Validate mission references and localized numeric rows in mounted tables."""

import csv
import re
from collections import defaultdict, deque
from collections.abc import Set
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from functools import wraps
from graphlib import CycleError, TopologicalSorter

_COUNTER = re.compile(r"/([1-9][0-9]{0,8})\s*$")


_CATALOG_CACHE = ContextVar("catalog_cache", default=None)


@contextmanager
def cache_catalog_reads():
    """Share validated source reads within a world load or compile operation."""
    if _CATALOG_CACHE.get() is not None:
        yield
        return
    token = _CATALOG_CACHE.set({})
    try:
        yield
    finally:
        _CATALOG_CACHE.reset(token)


def _table_stamp(root, table):
    """Identify the currently mounted versions and members of a localized table."""
    paths = sorted((root / "UpdateResPackage/ResData").glob(f"*/Table/{table}_JD.txt"))
    return tuple(
        (path, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        for path in paths
        for info in (path.stat(),)
    )


def _cached_localized(read):
    """Reuse a successfully validated projection and isolate returned mutable rows."""

    @wraps(read)
    def cached(
        root, table, keys, columns, *, optional=False, integers=False, canonical_integers=False, allow_disabled=False
    ):
        cache = _CATALOG_CACHE.get()
        flags = dict(
            optional=optional, integers=integers, canonical_integers=canonical_integers, allow_disabled=allow_disabled
        )
        if cache is None or (keys is not None and not isinstance(keys, Set)) or not isinstance(columns, (tuple, list)):
            return read(root, table, keys, columns, **flags)
        selector = None if keys is None else frozenset(keys)
        signature = (root, table, tuple(columns), tuple(flags.items()), _table_stamp(root, table))
        entries = cache.setdefault(signature, {})
        if selector in entries:
            return {key: row.copy() for key, row in entries[selector].items()}
        if selector is not None:
            for prior, rows in entries.items():
                if (prior is None or selector <= prior) and (optional or selector and selector <= rows.keys()):
                    return {key: row.copy() for key, row in rows.items() if key in selector}
        rows = read(root, table, keys, columns, **flags)
        entries[selector] = {key: row.copy() for key, row in rows.items()}
        return rows

    return cached


def _cached_links(read):
    """Reuse the validated full link graph while its source files are unchanged."""

    @wraps(read)
    def cached(root):
        cache = _CATALOG_CACHE.get()
        if cache is None:
            return read(root)
        signature = (root, "links", _table_stamp(root, "MisBase"))
        if signature in cache:
            return deepcopy(cache[signature])
        links = read(root)
        cache[signature] = deepcopy(links)
        return links

    return cached


def progress_counts(root, keys):
    """Read the objective totals displayed by every available dictionary.

    Args:
        root: Mounted catalog root.
        keys: Numeric mission IDs to inspect.

    Returns:
        Counts in consecutive slot order. Missions with no displayed total
        in any locale are absent. An inconsistent or ambiguous total maps
        to None and must not be supplied from a fallback.
    """
    if not keys:
        return {}
    result = {}
    paths = sorted((root / "UpdateResPackage/ResData").glob("*/Table/MisDictionary_JD.txt"))
    fields = [f"ProgressText{index}" for index in range(3)]
    for path in paths:
        seen = set()
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, delimiter="\t")
            headers = reader.fieldnames or []
            if any(headers.count(name) > 1 for name in fields):
                raise ValueError(f"Duplicate objective counter column in {path}")
            for row in reader:
                raw = row.get("Id")
                if not raw or not raw.isdecimal() or (key := int(raw)) not in keys:
                    continue
                if key in seen:
                    raise ValueError(f"Duplicate objective counter row {key} in {path}")
                seen.add(key)
                values = [(row.get(field) or "").strip() for field in fields]
                while values and not values[-1]:
                    values.pop()
                matches = [_COUNTER.search(value) for value in values]
                totals = [int(match[1]) for match in matches if match] if all(matches) else None
                if result.setdefault(key, totals) != totals:
                    result[key] = None
        for key in keys - seen:
            result[key] = None
    return {key: totals for key, totals in result.items() if totals != []}


def _integer_record(key, values, columns, path, label, line, *, first, extra):
    """Validate requested cells and recognize the optional description row."""
    if extra or None in values:
        raise ValueError(f"Invalid {label} in {path}:{line}")
    if first and all(value.strip() and not value.strip().lstrip("+-").isdecimal() for value in (key, *values)):
        return False
    if not key.isdecimal():
        raise ValueError(f"Invalid {label} in {path}:{line}")
    for name, value in zip(columns, values):
        try:
            int(value)
        except ValueError:
            raise ValueError(f"Invalid {label} field {name} in {path}:{line}") from None
    return True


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
        values = tuple(row[name] for name in columns)
        if _integer_record(key, values, columns, path, label, reader.line_num, first=first, extra=None in row):
            yield row
        first = False


def _localized_records(reader, headers, columns, keys, path, table, *, numeric, allow_disabled):
    """Yield only the requested cells without building full dictionaries for unrelated rows."""
    id_index = headers.index("Id")
    indexes = tuple(headers.index(column) for column in columns)
    expected_width = len(headers)
    first = True
    for record in reader:
        if not record:
            continue
        width = len(record)
        key = record[id_index] if id_index < width else ""
        if allow_disabled and key.startswith("#") and key[1:].isdecimal() and int(key[1:]) in keys:
            key = key[1:]
        elif numeric and key.startswith("#"):
            continue
        if numeric:
            cells = tuple(record[index] if index < width else None for index in indexes)
            valid = _integer_record(
                key, cells, columns, path, table, reader.line_num, first=first, extra=width > expected_width
            )
            first = False
            if not valid:
                continue
        if not key.isdecimal():
            continue
        identifier = int(key)
        if keys is not None and identifier not in keys:
            continue
        if width > expected_width:
            raise ValueError(f"Extra {table} fields in {path}:{reader.line_num}")
        if not numeric:
            cells = tuple(record[index] if index < width else None for index in indexes)
        yield identifier, cells


@_cached_localized
def localized_rows(
    root, table, keys, columns, *, optional=False, integers=False, canonical_integers=False, allow_disabled=False
):
    """Select gameplay fields and require agreement between available languages.

    Args:
        root: Mounted resource root.
        table: JD table name without its suffix.
        keys: Row IDs referenced by the previous table, or None for all rows.
        columns: Required numeric columns, excluding the row ID.
        optional: Permit absent rows or an entirely missing field group.
        integers: Validate every row before filtering the numeric catalog.
        canonical_integers: Validate all integer cells and compare canonical decimal values.
        allow_disabled: Also read explicitly selected rows whose numeric ID is prefixed by a comment marker.

    Returns:
        Selected numeric strings indexed by ID.

    Raises:
        ValueError: A row, column or localized copy is inconsistent.
    """
    if allow_disabled and keys is None:
        raise ValueError("Disabled catalog rows require explicit IDs")
    columns = tuple(columns)
    result = None
    for path in sorted((root / "UpdateResPackage/ResData").glob(f"*/Table/{table}_JD.txt")):
        rows = {}
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, delimiter="\t")
            headers = next(reader, ())
            if optional and not any(name in headers for name in columns):
                if result:
                    raise ValueError(f"Inconsistent {table} columns in {path}")
                result = {}
                continue
            if any(headers.count(name) != 1 for name in ("Id", *columns)):
                raise ValueError(f"Missing or duplicate {table} columns in {path}")
            records = _localized_records(
                reader,
                headers,
                columns,
                keys,
                path,
                table,
                numeric=integers or canonical_integers,
                allow_disabled=allow_disabled,
            )
            for key, cells in records:
                if canonical_integers:
                    cells = tuple(str(int(value)) for value in cells)
                if key in rows or (not all(cells) and (not optional or any(cells))):
                    raise ValueError(f"Invalid {table} row {key} in {path}")
                rows[key] = dict(zip(columns, cells))
        if (not optional and keys is not None and rows.keys() != keys) or (result is not None and rows != result):
            raise ValueError(f"Missing or inconsistent {table} records in {path}")
        result = rows
    if optional:
        return {key: row for key, row in (result or {}).items() if all(row.values())}
    if not result:
        raise ValueError(f"Missing {table} starter data")
    return result


@_cached_links
def read_mission_links(root):
    """Check that the same branches lead to the same tasks in each locale.

    Allow one text description before the data, ignoring commented rows.
    Compare each translation against the first table in sorted path order.

    Args:
        root: Mounted CDN directory.

    Returns:
        Client-only flag, positive successor IDs by branch, and optional type pair for each task.

    Raises:
        ValueError: A link is malformed, duplicated or inconsistent across locales.
        OSError: A mounted table cannot be read.
    """
    catalog = None
    column_names = None
    for path in sorted((root / "UpdateResPackage/ResData").glob("*/Table/MisBase_JD.txt")):
        links = {}
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
            headers = rows.fieldnames or []
            branches = [key for key in headers if re.fullmatch(r"Next\w*MisID\d+", key)]
            if not branches or not {"Id", "IsClientMis"}.issubset(headers):
                raise ValueError(f"Missing mission link columns in {path}")
            types = ("MisType", "LogicType") if {"MisType", "LogicType"}.intersection(headers) else ()
            columns = ("Id", "IsClientMis", *branches, *types)
            if any(headers.count(key) != 1 for key in columns):
                raise ValueError(f"Missing or duplicate mission link columns in {path}")
            if column_names is not None and set(columns) != column_names:
                raise ValueError(f"Inconsistent mission link columns in {path}")
            column_names = set(columns)
            for row in integer_rows(rows, path, "mission links", columns[1:]):
                identifier = row["Id"]
                try:
                    if row["IsClientMis"] not in ("0", "1"):
                        raise ValueError
                    key = int(identifier)
                    if key in links:
                        raise ValueError
                    targets = {name: target for name in branches if (target := int(row[name])) > 0}
                    type_pair = tuple(int(row[name]) for name in types) if types else (None, None)
                except ValueError:
                    raise ValueError(f"Invalid mission links in {path}:{rows.line_num}") from None
                links[key] = row["IsClientMis"] == "1", targets, type_pair
                if catalog is not None and catalog.get(key) != links[key]:
                    issue = "changed" if key in catalog else "extra"
                    raise ValueError(f"Inconsistent mission links in {path}:{rows.line_num}: {issue} ID {key}")
        if catalog is None:
            catalog = links
        elif len(links) != len(catalog):
            missing = min(catalog.keys() - links.keys())
            raise ValueError(f"Inconsistent mission links in {path}: missing ID {missing}")
    if not catalog:
        raise ValueError("Missing CDN mission links")

    return catalog


def read_mission_server_rows(root):
    """Read the numeric admission, reward and objective references of each quest.

    Args:
        root: Mounted resource root.

    Returns:
        Validated source rows by mission ID.

    Raises:
        ValueError: A row is invalid or inconsistent across locales.
    """
    return localized_rows(
        root,
        "MisBase",
        None,
        (
            "LimitID",
            "BonusID",
            "ScriptID",
            "AutoAccept",
            "AutoComit",
            "EventTriggerID",
            "IsCanAbandon",
            "LogicID0",
            "LogicID1",
            "LogicID2",
        ),
        integers=True,
    )


def read_mission_contacts(root, keys):
    """Read acceptance, delivery and first target coordinates for selected quests.

    Args:
        root: Mounted resource root.
        keys: Selected mission IDs.

    Returns:
        Validated contact fields by mission ID.

    Raises:
        ValueError: A localized contact row is absent or inconsistent.
    """
    fields = tuple(
        prefix + field + suffix
        for prefix, suffix in (("Acept", ""), ("Comit", ""), ("Tar", "0"))
        for field in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ")
    )
    return localized_rows(root, "MisDictionary", keys, (*fields, "AceptIsFly", "ComitIsFly", "TarPosIsFly0"))


def positive_closure(incoming, alternatives, *, existing=(), blocked=()):
    """Find missions with an entry through positive requirements.

    Args:
        incoming: All prerequisite IDs by pending mission, including alternative IDs.
        alternatives: Optional OR group by mission. Other incoming IDs are mandatory.
        existing: Already available missions.
        blocked: Mission IDs that cannot become available during this analysis.

    Returns:
        Existing missions and pending missions with a structurally reachable entry.
    """
    blocked = set(blocked)
    enabled = set(existing) - blocked
    following = defaultdict(set)
    required, choices = {}, {}
    for key in incoming.keys() - enabled - blocked:
        parents = set(incoming[key])
        choices[key] = set(alternatives.get(key, ()))
        required[key] = parents - choices[key]
        for parent in parents:
            following[parent].add(key)
    queue = deque(enabled)
    for key in required:
        if not required[key] and key not in alternatives:
            enabled.add(key)
            queue.append(key)
    while queue:
        parent = queue.popleft()
        for key in following[parent] - enabled:
            required[key].discard(parent)
            if choices[key] is not None and parent in choices[key]:
                choices[key] = None
            if not required[key] and (key not in alternatives or choices[key] is None):
                enabled.add(key)
                queue.append(key)
    return enabled


def _stalled_prerequisites(incoming):
    """Return pending missions that cannot be topologically ordered.

    Args:
        incoming: Dependency IDs by mission.

    Returns:
        Mission IDs left after exhausting the acyclic entries.
    """
    sorter = TopologicalSorter(incoming)
    try:
        sorter.prepare()
    except CycleError:
        pass
    else:
        return set()
    stalled = set(incoming)
    while ready := sorter.get_ready():
        stalled.difference_update(ready)
        sorter.done(*ready)
    return stalled


def linearize_prerequisites(incoming, alternatives, *, existing=(), blocked=()):
    """Remove stalled OR entries that cannot precede a mission's first admission.

    For a rule with a reachable independent entry, omit stalled alternative
    parents that cannot be reached without the destination. Preserve genuinely
    independent entrances even if they prevent a linear ordering, and retain a
    closed cycle when no alternate entrance exists.

    Args:
        incoming: All prerequisite IDs by pending mission, including alternative IDs.
        alternatives: OR groups indexed by pending mission. Other incoming IDs are mandatory.
        existing: Previously configured mission IDs.
        blocked: Known unavailable missions, whose own review cannot require a parent.

    Returns:
        Prerequisite tuples in source order for topological review. Cycles that cannot
        be represented by this review remain in the returned graph.
    """
    result = {key: tuple(parents) for key, parents in incoming.items()}
    stalled = _stalled_prerequisites(result)
    blocked = set(blocked)
    if stalled & blocked:
        for key in stalled & blocked:
            result[key] = ()
        stalled = _stalled_prerequisites(result)
    if not stalled:
        return result
    acyclic = {key: parents for key, parents in incoming.items() if key not in stalled}
    enabled = positive_closure(acyclic, alternatives, existing=existing, blocked=blocked)
    cyclic = {key: incoming[key] for key in stalled}
    for key in sorted(alternatives.keys() & stalled):
        independent = positive_closure(cyclic, alternatives, existing=enabled, blocked=blocked | {key})
        parents = set(alternatives[key])
        if not parents & independent:
            continue
        back_edges = parents & (stalled - independent)
        result[key] = tuple(parent for parent in result[key] if parent not in back_edges)
    return result


def private_arrival_point(ground, entry, scene_id):
    """Keep the mounted entry or correct a nearby unambiguous floor.

    Args:
        ground: Navigation grid for the private scene.
        entry: Mounted position in scene coordinates.
        scene_id: Destination ID for diagnostics.

    Returns:
        The original position or its projection onto the only safe floor.

    Raises:
        ValueError: The entry is ambiguous, conditional or too far from the ground.
    """
    if ground.on_surface(entry):
        return tuple(entry)
    x, y, z = entry
    heights = set(ground.surfaces_at(x, z))
    if len(heights) != 1 or abs(min(heights) - y) > 1:
        raise ValueError(f"Unverified mounted arrival height for scene {scene_id}")
    return ground.resolve_entry((x, min(heights), z))


def survey_destination(row):
    """Find a private destination referenced by a pickup departure area.

    Args:
        row: Combined numeric objective, contact and trigger fields.

    Returns:
        The distinct scene ID for a single manual, grounded departure, or None.
    """
    destination = int(row["TarNpcSceneID0"])
    source = int(row["AceptNpcSceneID"])
    if (
        source <= 0
        or destination <= 0
        or destination == source
        or row["AutoAccept"] != "0"
        or row["AutoAcceptTrigerType"] not in ("0", "1")
        or row["AutoComit"] != "1"
        or any(int(row[field]) > 0 for field in ("LogicID1", "LogicID2", "ScriptID"))
        or any(int(row[field]) for field in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"))
        or any(
            int(row[field]) != -1 for field in ("AceptNpcDataID", "TarNpcDataID0", "ComitNpcDataID", "ComitNpcSceneID")
        )
        or any(float(row[f"ComitPos{axis}"]) != -1 for axis in "XYZ")
        or any(float(row[f"AceptPos{axis}"]) != float(row[f"TarPos{axis}0"]) for axis in "XYZ")
    ):
        return None
    return destination


def private_departure_point(root, key, source, destination, ground):
    """Use the exact mounted survey area as an explicitly selected copy entry.

    The private copy must be sourced from the departure city and the
    mounted mission must name the same position in both scenes. Require
    a supported, unconditional floor without correcting its coordinates.

    Args:
        root: Mounted numeric resource directory.
        key: Mission ID explicitly selected for the copy entry.
        source: Public departure scene ID.
        destination: Private destination scene ID.
        ground: Destination navigation grid.

    Returns:
        Original mounted departure position in destination coordinates.

    Raises:
        ValueError: Mission, source scene, copy or entry floor is incompatible.
    """
    fields = (
        "MisType",
        "LogicType",
        "IsClientMis",
        "LogicID1",
        "LogicID2",
        "ScriptID",
        "AutoAccept",
        "AutoAcceptTrigerType",
        "AutoComit",
    )
    mission = localized_rows(root, "MisBase", {key}, fields, canonical_integers=True)[key]
    placement = read_mission_contacts(root, {key})[key]
    scene = localized_rows(root, "SceneClass", {destination}, ("Type", "CopySceneID", "SourceSceneClass"))[destination]
    if (
        (mission["MisType"], mission["LogicType"], mission["IsClientMis"]) != ("2", "7", "0")
        or survey_destination(mission | placement) != destination
        or int(placement["AceptNpcSceneID"]) != source
        or int(scene["Type"]) != 2
        or int(scene["CopySceneID"]) <= 0
        or int(scene["SourceSceneClass"]) != source
    ):
        raise ValueError(f"Incompatible survey entry for mission {key}")
    point = tuple(float(placement[f"TarPos{axis}0"]) for axis in "XYZ")
    if not ground.on_surface(point):
        raise ValueError(f"Unverified mounted survey entry for mission {key}")
    ground.resolve_entry(point)
    return point


def predecessor_links(catalog, keys):
    """Index all direct incoming links for the selected mission IDs.

    Args:
        catalog: Validated mission links indexed by source ID.
        keys: Target mission IDs to include, even when they have no parent.

    Returns:
        Target IDs mapped to source IDs and their branch columns.
    """
    incoming = {key: {} for key in keys}
    for parent, (_, links, _) in catalog.items():
        for column, child in links.items():
            if child in incoming:
                incoming[child].setdefault(parent, []).append(column)
    return incoming


def profession_column(columns):
    """Select the canonical slot for one profession when several slots share a target.

    Args:
        columns: Source columns reaching the same destination.

    Returns:
        The first actual slot, or None for mixed professions or ordinary links.
    """
    names = {re.sub(r"[0-9]+$", "", column) for column in columns}
    if len(names) != 1 or not re.fullmatch(r"Next[A-Za-z]+MisID", names.pop()):
        return None
    return min(columns)


def unconditional_predecessors(catalog, keys, label, *, server_backed=()):
    """Select direct, unconditional server predecessors for each chosen quest.

    Args:
        catalog: Validated mission links indexed by quest ID.
        keys: Selected quest IDs.
        label: Description of selected quests for diagnostics.
        server_backed: Explicitly modeled client milestones that have server state.

    Returns:
        Predecessor IDs in catalog order, grouped by each selected quest.

    Raises:
        ValueError: An incoming route uses a branch or client-side predecessor.
    """
    incoming = {key: [] for key in keys}
    for previous, (client, links, _) in catalog.items():
        for branch, key in links.items():
            if key not in incoming:
                continue
            if (client and previous not in server_backed) or branch != "NextMisID0" or len(links) != 1:
                raise ValueError(f"Ambiguous predecessor {previous} for {label} {key}")
            incoming[key].append(previous)
    return incoming
