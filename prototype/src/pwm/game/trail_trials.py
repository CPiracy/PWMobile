"""Authoritative, resumable objectives along a checked ground route."""

from dataclasses import dataclass
from math import dist


@dataclass(frozen=True)
class TrailPhase:
    """Hold the movement phase and clock origin for one authenticated session."""

    index: int
    started: float


@dataclass(frozen=True)
class Trail:
    """Define one route, its optional moving guide, and hazards."""

    mode: str
    positions: tuple[tuple[float, float, float], ...]
    radius: float
    seconds: float
    leash: float
    maximum_seconds: float
    actor_data_id: int | None
    underwater: bool
    hazards: tuple
    manual_report: bool = False

    @property
    def goal_count(self):
        """Return the number of ordered movement legs to credit."""
        return len(self.positions) - 1

    def actor_position(self, phase, now):
        """Return the server-controlled guide location for the active leg."""
        ratio = min(1.0, max(0.0, (now - phase.started) / self.seconds))
        start, end = self.positions[phase.index : phase.index + 2]
        return tuple(origin + (finish - origin) * ratio for origin, finish in zip(start, end))

    def advance(self, index, phase, origin, destination, now):
        """Evaluate one accepted movement against the current ordered route leg.

        Args:
            index: Number of already credited legs from the role's journal.
            phase: Current attempt from its authenticated transport, if present.
            origin: Authoritative position before this movement.
            destination: Authoritative destination of this movement.
            now: World clock time attached to this move.

        Returns:
            The next pending phase and whether this move earned one leg.
        """
        start, goal = self.positions[index : index + 2]
        if any(hazard.blocks_move(origin, destination) for hazard in self.hazards):
            return None, False
        if phase is None or phase.index != index:
            if dist(origin, start) <= self.radius:
                phase = TrailPhase(index, now)
            elif dist(destination, start) <= self.radius:
                return TrailPhase(index, now), False
            else:
                return None, False
        elapsed = now - phase.started
        if not 0 <= elapsed <= self.maximum_seconds:
            return None, False
        if self.actor_data_id is not None and dist(destination, self.actor_position(phase, now)) > self.leash:
            return None, False
        if elapsed < self.seconds or dist(destination, goal) > self.radius or origin == destination:
            return phase, False
        return (TrailPhase(index + 1, now) if index + 1 < self.goal_count else None), True


def parse_trail(profile):
    """Validate route coordinates, actor bindings, timing and hazard placement."""
    from pwm.game.global_missions import parse_area

    if not isinstance(profile, dict) or profile.keys() - {
        "mode",
        "positions",
        "radius",
        "seconds",
        "leash",
        "maximum_seconds",
        "actor_data_id",
        "underwater",
        "hazards",
        "manual_report",
    }:
        raise ValueError("Invalid trial route fields")
    mode = profile.get("mode")
    actor = profile.get("actor_data_id")
    follows = mode in ("follow", "escort")
    if mode not in ("follow", "escort", "evade", "stealth", "swim") or follows != (actor is not None):
        raise ValueError("A trail needs a supported movement mode and matching guide")
    underwater = profile.get("underwater", mode == "swim")
    if type(underwater) is not bool or mode == "swim" and not underwater:
        raise ValueError("A swimming trial requires underwater movement")
    if actor is not None and (type(actor) is not int or not 1 <= actor < 2**31):
        raise ValueError("Invalid trail guide")
    radius, seconds = profile.get("radius"), profile.get("seconds")
    leash = profile.get("leash", 2.5)
    limit = profile.get("maximum_seconds", 30.0)
    if (
        type(radius) not in (int, float)
        or not 0 < radius <= 2
        or type(seconds) not in (int, float)
        or not 0.1 <= seconds <= 30
        or type(limit) not in (int, float)
        or not seconds < limit <= 180
        or type(leash) not in (int, float)
        or not radius < leash <= 8
    ):
        raise ValueError("Invalid trail radius or clock bounds")
    positions = profile.get("positions")
    if not isinstance(positions, list) or not 3 <= len(positions) <= 64:
        raise ValueError("A trail requires a start and at least two destinations")
    points = tuple(parse_area(point, radius).position for point in positions)
    for index, point in enumerate(points):
        if any(dist(point, earlier) <= 2 * radius for earlier in points[:index]):
            raise ValueError("Trail checkpoints must have distinct areas")
        if index and dist(point, points[index - 1]) > 8:
            raise ValueError("Trail checkpoints must remain within one short leg")
    hazards = profile.get("hazards", [])
    if not isinstance(hazards, list) or any(
        not isinstance(hazard, dict) or hazard.keys() != {"position", "radius"} for hazard in hazards
    ):
        raise ValueError("Invalid trail hazards")
    areas = tuple(parse_area(hazard["position"], hazard["radius"]) for hazard in hazards)
    if any(dist(area.position, point) <= area.radius + radius for area in areas for point in points):
        raise ValueError("A hazard cannot cover a trail checkpoint")
    if (mode in ("evade", "stealth") and not areas) or (follows and areas):
        raise ValueError("Trail hazards must match the movement mode")
    manual_report = profile.get("manual_report", False)
    if type(manual_report) is not bool:
        raise ValueError("A trial's manual report setting must be boolean")
    return Trail(mode, points, radius, seconds, leash, limit, actor, underwater, areas, manual_report)


def check_trail_scene(quest, scene):
    """Reject the authored trial when any checkpoint lacks the declared terrain."""
    trail = quest.trail
    ground = scene.ground
    if not scene.require_ground_contact or ground is None:
        raise ValueError(f"Trial {quest.mission_id} requires checked terrain")
    if trail.underwater:
        if not scene.allow_pole_swim or not all(ground.in_water(point) for point in trail.positions):
            raise ValueError(f"Trial {quest.mission_id} requires swimming areas")
    elif not all(ground.on_surface(point) for point in trail.positions):
        raise ValueError(f"Trial {quest.mission_id} requires grounded checkpoints")
    if trail.actor_data_id is not None and not all(
        scene.accepts_move(start, end) for start, end in zip(trail.positions, trail.positions[1:])
    ):
        raise ValueError(f"Trial {quest.mission_id} guide cannot walk its authored route")
