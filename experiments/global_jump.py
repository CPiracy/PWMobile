"""Encode the first jump phase in an authored flat ground area."""

import math
import struct

from global_flight import practice_surface
from global_wire import integer, real, scalar_fields


REPORT = 12027
NOTIFY = 11101
REPORT_FIELDS = {tag: 0 if tag in (1, 6) else 5 for tag in range(1, 11)}


def start_notification(payload, server_id, ground, start):
    """Validate a first-phase report and project its anchor onto stable ground.

    The straight path between the two ground positions must support ordinary
    movement. The result is a short-range animation event.

    Args:
        payload: Unmasked native jump report.
        server_id: Confirmed scene object ID of the actor.
        ground: Surface geometry for the authored scene.
        start: Actor's current saved ground position.

    Returns:
        The network notification body, or None for an unsupported report.
    """
    if not 0 < server_id < 2**31:
        return None
    try:
        pairs = list(scalar_fields(payload, wire_types=REPORT_FIELDS))
    except (IndexError, ValueError):
        return None
    fields = dict(pairs)
    if len(pairs) != 10 or len(fields) != 10 or fields[1] != 1 or fields[6] != 1:
        return None
    values = tuple(struct.unpack("<f", fields[tag])[0] for tag in (2, 3, 4, 5, 7, 8, 9, 10))
    if not all(map(math.isfinite, values)):
        return None
    x, y, z, timestamp, dx, dy, dz, delta = values
    if (timestamp < 0 or not 0 <= delta <= 0.34 or math.hypot(dx, dy, dz) > 4
            or math.hypot(x - start[0], z - start[2]) > 2):
        return None

    origin = practice_surface(ground, start)
    anchor = practice_surface(ground, (x, y, z))
    if (origin is None or anchor is None or origin[1] != anchor[1] or not -0.01 <= y - anchor[1] <= 4
            or not ground.supports_grounded_move(start, anchor)):
        return None
    return (integer(1, server_id) + integer(2, 1)
            + b"".join(real(tag, value) for tag, value in enumerate((*anchor, timestamp), 3))
            + integer(7, 1) + b"".join(real(tag, value) for tag, value in enumerate((dx, dy, dz, delta), 8)))
