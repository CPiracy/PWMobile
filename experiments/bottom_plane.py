"""Share archive-derived Bottom Plane starts with the local acceptance tools."""

import json

ORIGIN = (193.39, 499.66, 212.15)
ROUTES = {
    450: ("fb_piaomiaoju", 4205, 4169, False),
    451: ("fb_ronghuoxin", 4170, 4171, True),
}


def recorded_walk(trace, scene_id):
    """Read the single diagnostic assignment and the saved steps for one scene.

    Args:
        trace: Path to the archived local diagnostic trace.
        scene_id: One Bottom Plane class number.

    Returns:
        The assigned point and the subsequent saved points.

    Raises:
        ValueError: The archive does not contain exactly one assignment for the scene.
    """
    records = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    (start,) = [
        tuple(row["position"]) for row in records if row["event"] == "game_scene_assigned" and row["scene"] == scene_id
    ]
    steps = [
        tuple(row["position"]) for row in records if row["event"] == "game_position_saved" and row["scene"] == scene_id
    ]
    return start, steps
