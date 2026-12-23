"""Bind cultivation objectives to the mounted rank and threshold graph."""

from collections import defaultdict

from pwm.config.mission_catalog import localized_rows, predecessor_links, read_mission_links

_LIMIT_FIELDS = (
    "DefaultMisLimit",
    "YaoShouMisLimit",
    "YaoJingMisLimit",
    "YuMangMisLimit",
    "YuLingMisLimit",
    "WuXiaMisLimit",
    "FaShiMisLimit",
    *(f"ProfessionMissLimit{i}" for i in range(1, 11)),
)
_RANK_FIELDS = (
    *_LIMIT_FIELDS,
    "Camp",
    "OppositionXiuZhenLevel",
    "NextXiuZhenLevel0",
    "NextXiuZhenLevel1",
    "OpenLevel",
)
_LEVEL_FIELDS = ("XianXiuZhenID", "MoXiuZhenID")


def rank_thresholds(ranks, levels):
    """Match the first cultivation level in each verified rank and lineage.

    Args:
        ranks: Mounted rank rows indexed by rank ID.
        levels: Mounted cultivation levels indexed by level ID.

    Returns:
        Minimum attained cultivation level for each fully identified rank.

    Raises:
        ValueError: A mounted level names incompatible or unknown lineages.
    """
    thresholds = {}
    for level, row in sorted(levels.items()):
        xian, mo = (int(row[field]) for field in _LEVEL_FIELDS)
        if level <= 0 or xian not in ranks or mo not in ranks:
            raise ValueError("Cultivation level refers to an unknown rank")
        if xian == mo:
            valid = int(ranks[xian]["Camp"]) == -1
        else:
            valid = (
                int(ranks[xian]["Camp"]) == 0
                and int(ranks[mo]["Camp"]) == 1
                and int(ranks[xian]["OppositionXiuZhenLevel"]) == mo
                and int(ranks[mo]["OppositionXiuZhenLevel"]) == xian
            )
        if not valid:
            raise ValueError("Cultivation level refers to incompatible rank lineages")
        thresholds.setdefault(xian, level)
        thresholds.setdefault(mo, level)
    return thresholds


def rank_descendants(ranks, thresholds, start):
    """Collect known later ranks without crossing to the opposing lineage.

    Args:
        ranks: Verified rank graph.
        thresholds: Minimum cultivation levels for known ranks.
        start: Rank required by the objective.

    Returns:
        Records describing ranks that can prove this milestone.
    """
    pending = [start]
    reached = set()
    while pending:
        rank = pending.pop()
        if rank in reached:
            continue
        reached.add(rank)
        row = ranks[rank]
        camp = int(row["Camp"])
        for index in range(2):
            target = int(row[f"NextXiuZhenLevel{index}"])
            if (
                target in ranks
                and target in thresholds
                and thresholds[target] > thresholds[rank]
                and int(ranks[target]["Camp"]) in ((-1, 0, 1) if camp == -1 else (camp,))
            ):
                pending.append(target)
    return [
        {"rank_id": rank, "camp": int(ranks[rank]["Camp"]), "min_level": thresholds[rank]} for rank in sorted(reached)
    ]


def resolve_cultivation(root, ids, *, catalog=None, fallback=None):
    """Resolve reviewed cultivation milestones through their trial limit references.

    Rank templates refer to the preceding advancement trial's limit ID.
    Opposing ranks can share that trial, so require a unique downstream
    trial limit that also agrees with the rank graph before choosing one.

    Args:
        root: Mounted numeric resource directory.
        ids: Selected positive mission IDs.
        catalog: Previously verified mounted mission graph, if available.
        fallback: Local rank selectors for missing trial references only.

    Returns:
        Records containing proven rank and threshold evidence or an explicit
        unresolved status with its reason. Unknown ranks have no threshold.

    Raises:
        ValueError: Mission identifiers or mounted localized data are inconsistent.
    """
    ids = tuple(ids)
    if any(type(key) is not int or key <= 0 for key in ids):
        raise ValueError("Cultivation requires positive mission IDs")
    ids = set(ids)
    fallback = fallback or {}
    if fallback.keys() - ids or any(type(rank) is not int or rank <= 0 for rank in fallback.values()):
        raise ValueError("Invalid local cultivation rank selector")
    if not ids:
        return {}
    directory = root / "UpdateResPackage/ResData"
    rank_languages = {path.parent.parent for path in directory.glob("*/Table/XiuZhenLevel_JD.txt")}
    level_languages = {path.parent.parent for path in directory.glob("*/Table/XiuZhenLevelUp_JD.txt")}
    if not rank_languages or rank_languages != level_languages:
        raise ValueError("Missing or inconsistent cultivation catalog languages")
    ranks = localized_rows(root, "XiuZhenLevel", None, _RANK_FIELDS, canonical_integers=True)
    levels = localized_rows(root, "XiuZhenLevelUp", None, _LEVEL_FIELDS, canonical_integers=True)
    thresholds = rank_thresholds(ranks, levels)
    limits = defaultdict(set)
    for rank, row in ranks.items():
        for field in _LIMIT_FIELDS:
            if (limit := int(row[field])) > 0:
                limits[limit].add(rank)

    if catalog is None:
        catalog = read_mission_links(root)
    incoming = predecessor_links(catalog, ids)
    referenced = ids & catalog.keys()
    referenced |= {parent for edges in incoming.values() for parent in edges}
    referenced |= {child for key in ids & catalog.keys() if (child := catalog[key][1].get("NextMisID0")) in catalog}
    missions = (
        localized_rows(root, "MisBase", referenced, ("LimitID", "LogicID0"), canonical_integers=True)
        if referenced
        else {}
    )
    bindings = {}
    for key in sorted(ids):
        result = {"status": "unresolved", "source": "cdn", "reason": "missing_parent"}
        bindings[key] = result
        if key not in catalog:
            result["reason"] = "unknown_mission"
            continue
        if len(incoming[key]) > 1:
            result["reason"] = "ambiguous_parent"
            continue
        parent, predecessors = next(iter(incoming[key].items()), (None, []))
        result["parent"] = parent
        if parent is not None and (
            catalog[parent][0] or len(predecessors) != 1 or predecessors[0] not in ("NextMisID0", "NextMisID1")
        ):
            result["reason"] = "unsupported_parent"
            continue
        client, successors, pair = catalog[key]
        logic = int(missions[key]["LogicID0"])
        if client or not (
            pair == (1, 13)
            and logic == 999
            or pair == (1, 5)
            and logic in (166, 167, 168)
            or pair == (2, 5)
            and logic == 183
            or pair == (2, 13)
            and logic == 666
        ):
            result["reason"] = "unsupported_shape"
            continue
        candidates = limits[int(missions[parent]["LimitID"])] if parent is not None else set()
        source = "predecessor_limit"
        if key in fallback:
            if candidates or fallback[key] not in thresholds:
                raise ValueError(f"Unverified or redundant local cultivation rank for mission {key}")
            candidates = {fallback[key]}
            source = "authored"
        elif not candidates:
            result["reason"] = "missing_rank_reference" if parent is not None else "missing_parent"
            continue
        if len(candidates) > 1:
            result["reason"] = "ambiguous_rank"
            if len(candidates) != 2:
                continue
            left, right = sorted(candidates)
            if (
                int(ranks[left]["OppositionXiuZhenLevel"]) != right
                or int(ranks[right]["OppositionXiuZhenLevel"]) != left
                or {int(ranks[left]["Camp"]), int(ranks[right]["Camp"])} != {0, 1}
            ):
                continue
            child = successors.get("NextMisID0")
            if child not in missions or catalog[child][0]:
                continue
            next_ranks = limits[int(missions[child]["LimitID"])]
            if len(next_ranks) != 1:
                continue
            candidates = {rank for rank in candidates if int(ranks[rank]["NextXiuZhenLevel0"]) in next_ranks}
            if len(candidates) != 1:
                continue
            source = "predecessor_and_successor_limits"
        (rank,) = candidates
        row = ranks[rank]
        camp = int(row["Camp"])
        if rank not in thresholds or camp not in (-1, 0, 1) or int(row["OpenLevel"]) <= 0:
            result["reason"] = "missing_rank_threshold"
            continue
        bindings[key] = {
            "status": "ready",
            "source": source,
            "rank_id": rank,
            "camp": camp,
            "min_level": thresholds[rank],
            "min_role_level": int(row["OpenLevel"]),
            "parent": parent,
            "eligible_ranks": rank_descendants(ranks, thresholds, rank),
        }
    for key in fallback:
        if bindings[key]["source"] != "authored":
            raise ValueError(f"Unresolved local cultivation rank for mission {key}")
    return bindings


def cultivation_fact_met(binding, *, rank_id, camp, level):
    """Check a known attained rank and cultivation level against a resolved objective.

    Args:
        binding: Result of resolve_cultivation for the selected objective.
        rank_id: Attained rank stored by the server.
        camp: Confirmed lineage, or -1 for a neutral rank.
        level: Attained cultivation level stored by the server.

    Returns:
        Whether the current rank and level prove the required achievement.
    """
    if binding.get("status") != "ready" or any(type(value) is not int for value in (rank_id, camp, level)):
        return False
    return any(
        current["rank_id"] == rank_id and current["camp"] == camp and current["min_level"] <= level
        for current in binding["eligible_ranks"]
    )
