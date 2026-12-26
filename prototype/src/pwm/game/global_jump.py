"""Validate jump reports for authored ground practice and scoped landings."""

import math
import struct
from dataclasses import dataclass

from pwm.game.global_flight import practice_surface
from pwm.game.global_inventory import positive_item_integer
from pwm.game.global_missions import MAX_MISSION_ID, MissionArea, parse_area
from pwm.protocol.catalog import command_type, single_values

REPORT = 12027
NOTIFY = 11101
MOVE = 13032
PHASES = ((1, 1), (1, 2), (2, 1), (3, 1), (3, 2), (3, 3), (3, 4), (3, 5), (0, 0))
REPORT_TIMEOUT = 0.6
LANDING_TIMEOUT = 0.4


@dataclass(frozen=True)
class LandingProfile:
    """Define one mission's departure and landing zones in the same scene."""

    mission_id: int
    departure: MissionArea
    landing: MissionArea

    @classmethod
    def parse(cls, profile, ground):
        """Read a two-zone profile whose centers lie on distinct POLE heights."""
        if (
            not isinstance(profile, dict)
            or profile.keys() != {"mission_id", "departure", "departure_radius", "landing", "landing_radius"}
            or not positive_item_integer(profile["mission_id"])
            or profile["mission_id"] > MAX_MISSION_ID
        ):
            raise ValueError("Invalid jump landing profile")
        departure = parse_area(profile["departure"], profile["departure_radius"])
        landing = parse_area(profile["landing"], profile["landing_radius"])
        if (
            departure.position[1] <= landing.position[1]
            or math.dist(departure.position, landing.position) <= departure.radius + landing.radius
            or any(surface(ground, zone.position) is None for zone in (departure, landing))
        ):
            raise ValueError("Jump landing requires distinct upper and lower surfaces")
        return cls(profile["mission_id"], departure, landing)


def landing_issue(profile, missions, scene_players):
    """Report a mission-gated landing that the server cannot enable.

    Args:
        profile: Optional landing configuration from the scene.
        missions: Registered missions by ID.
        scene_players: Whether the server tracks players in the scene.

    Returns:
        A diagnostic reason, or None when no dependency is missing.
    """
    if profile is not None:
        if not scene_players:
            return "requires scene players"
        if profile.mission_id not in missions:
            return f"missing mission {profile.mission_id}"
    return None


def surface(ground, position):
    """Project a point with exactly one matching unconditional POLE height."""
    x, y, z = position
    heights = {height for height in ground.surfaces_at(x, z) if abs(height - y) <= 0.02}
    if len(heights) == 1:
        try:
            return ground.resolve_entry((x, heights.pop(), z))
        except ValueError:
            pass
    return None


def departure_supported(ground, departure, origin, takeoff):
    """Check that the saved origin has recognized support at takeoff.

    Ground movement accepts positions within one cell step of a surface. If
    the saved origin is off the exact POLE height, the first report can
    identify the sole nearby surface on the same grounded path.

    Args:
        ground: POLE geometry for the active scene.
        departure: The authored departure zone.
        origin: The role's server-saved position.
        takeoff: Position in the first jump report.

    Returns:
        Whether the saved position has grounded support for the departure.
    """
    if surface(ground, origin) is not None:
        return True
    contact = surface(ground, takeoff)
    if contact is None or not departure.contains(contact):
        return False
    x, y, z = origin
    nearby = {height for height in ground.surfaces_at(x, z) if abs(height - y) <= ground.step}
    return (
        nearby == {contact[1]}
        and surface(ground, (x, contact[1], z)) is not None
        and ground.supports_grounded_move(origin, contact)
    )


@dataclass(frozen=True)
class Report:
    """Represent one decoded native jump report."""

    phase: tuple[int, int]
    position: tuple[float, float, float]
    timestamp: float
    motion: tuple[float, float, float, float]

    def notification(self, server_id, point=None):
        """Encode a confirmed report using the actor's public scene ID."""
        xyz = self.position if point is None else point
        x, y, z = xyz
        dx, dy, dz, delta = self.motion
        return command_type(NOTIFY)(
            f1=server_id,
            f2=self.phase[0],
            f3=x,
            f4=y,
            f5=z,
            f6=self.timestamp,
            f7=self.phase[1],
            f8=dx,
            f9=dy,
            f10=dz,
            f11=delta,
        ).SerializeToString()


def decode_report(payload, *, decoded=None):
    """Read exactly one of each native field and bound the reported motion."""
    fields = single_values(REPORT, payload, decoded=decoded)
    if not fields or fields.keys() != set(range(1, 11)):
        return None
    values = tuple(fields[tag] for tag in (2, 3, 4, 5, 7, 8, 9, 10))
    if not all(map(math.isfinite, values)):
        return None
    x, y, z, timestamp, dx, dy, dz, delta = values
    if timestamp < 0 or not 0 <= delta <= 0.34 or math.hypot(dx, dy, dz) > 4:
        return None
    return Report((fields[1], fields[6]), (x, y, z), timestamp, (dx, dy, dz, delta))


@dataclass
class JumpAttempt:
    """Track only the latest valid report and the client and server start times."""

    serial: int
    origin: tuple[float, float, float]
    report: Report
    started: float
    started_at: float
    received: float
    checkpoint_id: int | None = None
    highest_report_y: float = -math.inf

    def advance(self, report, now, *, ground_contact=False):
        """Accept the next bounded jump report.

        A stationary takeoff transition can share the timestamp of the initial
        report when the client emits both phases from the same simulation tick.
        Other reports must advance client time before position can change.
        At verified ground contact the client can place the actor directly
        on the surface below the last landing report.

        Args:
            report: Decoded native report for the active attempt.
            now: Current monotonic server time in seconds.
            ground_contact: The current terminal position was verified on the destination surface.

        Returns:
            Whether the report advanced the attempt.
        """
        previous = self.report
        step = PHASES.index(previous.phase)
        seconds = report.timestamp - previous.timestamp
        dx, dy, dz = (end - start for start, end in zip(previous.position, report.position))
        stationary_takeoff = (
            seconds == 0
            and previous.phase == (1, 1)
            and report.phase == (1, 2)
            and report.position == previous.position
            and report.motion[:3] == (0, 0, 0)
            and report.motion[3] > 0
        )
        surface_snap = (
            ground_contact and previous.phase == PHASES[-3] and report.phase == PHASES[-2] and dx == dz == 0 and dy < 0
        )
        if (
            report.phase not in PHASES[step : step + 2]
            or previous.phase == PHASES[-1]
            or now - self.received > REPORT_TIMEOUT
            or now - self.started_at > 45
            or not (0 < seconds <= 0.34 or stationary_takeoff)
            or report.timestamp - self.started > now - self.started_at + 0.35
            or math.hypot(dx, dy, dz) > 4
            or math.hypot(dx, dz) > 12 * seconds
            or dy > 25 * seconds
            or (dy < -30 * seconds and not surface_snap)
        ):
            return False
        if report.phase == PHASES[-1] and struct.pack("<3f", *report.position) != struct.pack(
            "<3f", *previous.position
        ):
            return False
        self.report, self.received = report, now
        self.highest_report_y = max(self.highest_report_y, report.position[1])
        return True

    def matches_move(self, payload, position, serial, now, *, decoded=None):
        """Match one exact terminal movement request before its short lease expires."""
        if (
            self.report.phase != PHASES[-1]
            or now - self.received > LANDING_TIMEOUT
            or self.serial != serial
            or position != self.report.position
        ):
            return False
        fields = single_values(MOVE, payload, decoded=decoded)
        return fields is not None and fields.get(4) in (0, 1) and fields.get(5, 0) == 0 and fields.get(6) == serial


def start_notification(report, server_id, ground, start):
    """Validate a first-phase report and project its anchor onto stable ground.

    The straight path between the two ground positions must support ordinary
    movement. The result is a short-range animation event.

    Args:
        report: Decoded native jump report, or None if malformed.
        server_id: Confirmed scene object ID of the actor.
        ground: Surface geometry for the authored scene.
        start: Actor's current saved ground position.

    Returns:
        The network notification body, or None for an unsupported report.
    """
    if not 0 < server_id < 2**31:
        return None
    if report is None or report.phase != PHASES[0]:
        return None
    x, y, z = report.position
    if math.hypot(x - start[0], z - start[2]) > 2:
        return None

    origin = practice_surface(ground, start)
    anchor = practice_surface(ground, (x, y, z))
    if (
        origin is None
        or anchor is None
        or origin[1] != anchor[1]
        or not -0.01 <= y - anchor[1] <= 4
        or not ground.supports_grounded_move(start, anchor)
    ):
        return None
    return report.notification(server_id, anchor)
