"""Synthetic adjacent-floor choices used by the local route replay."""
from itertools import pairwise, product

LAYERS = ((3551,), (3552, 3557), (3553, 3556), (3554, 3555))
REPLAY_ROUTES = ((3557, 3553, 3555), (3552, 3556, 3554), (3552, 3553, 3554), (3557, 3556, 3555))


def abyssal_examples(rows, scenes):
    """Pick reproducible diagnostic events without guessing the live lottery.

    Args:
        rows: ForeignLandEvent rows from the matching JD table.
        scenes: Scene IDs required for this replay.

    Returns:
        Lowest positive type-7 event ID without a predecessor per scene.

    Raises:
        ValueError: A row has an ambiguous ID or a requested scene has no match.
    """
    required = set(scenes)
    selected = {}
    seen = set()
    for row in rows:
        if not row["Id"].isdecimal():
            continue
        event = int(row["Id"])
        if event in seen:
            raise ValueError(f"Duplicate ForeignLandEvent ID {event}")
        seen.add(event)
        if not event or row["EvtType"] != "7" or row["PreEvtId"] != "-1":
            continue
        scene = int(row["SceneClassId"])
        if scene in required:
            selected[scene] = min(event, selected.get(scene, event))
    if missing := required - selected.keys():
        raise ValueError(f"No independent type-7 event for scenes {sorted(missing)}")
    return selected


def edges(layers):
    """Return all directed choices between adjacent layers."""
    return tuple(edge for left, right in pairwise(layers) for edge in product(left, right))


if __name__ == "__main__":
    print("From,To,Status")
    for source, destination in edges(LAYERS):
        print(f"{source},{destination},synthetic")
