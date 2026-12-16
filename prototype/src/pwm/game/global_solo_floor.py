"""Describe authored, per-character routes between solo event floors."""

from dataclasses import dataclass

from pwm.protocol.global_wire import blob, integer, real, scalar_fields

REQUEST = 12933
SYNC = 10044
DOORS = 10358
MIN_LEVEL = 119


@dataclass(frozen=True)
class Door:
    """Map one local object to a server-selected destination."""

    scene_class: int
    object_id: int
    position: tuple[float, float, float]
    data_id: int

    def __post_init__(self):
        if not isinstance(self.position, (list, tuple)) or any(
            type(i) is not int or not 0 < i < 2**31 for i in (self.scene_class, self.object_id, self.data_id)
        ):
            raise ValueError("Invalid door configuration")
        object.__setattr__(self, "position", tuple(self.position))


@dataclass(frozen=True)
class SoloFloor:
    """Keep the progression layer distinct from its displayed region."""

    layer: int
    region: int
    boss_id: int | None = None
    doors: tuple[Door, ...] = ()
    season_id: int | None = None
    season_start: int | None = None

    def __post_init__(self):
        if (
            type(self.layer) is not int
            or not 1 <= self.layer <= 50
            or type(self.region) is not int
            or not 1 <= self.region <= 7
        ):
            raise ValueError("Invalid solo floor layer or region")
        if self.season_id is not None and (
            self.layer != 1 or type(self.season_id) is not int or not 0 < self.season_id < 2**31
        ):
            raise ValueError("A season requires a positive ID on the first floor")
        if self.season_start is not None and (
            self.season_id is None or type(self.season_start) is not int or self.season_start <= 0
        ):
            raise ValueError("A season start requires a season ID and a positive epoch second")
        if self.doors == () and self.boss_id is None:
            return
        if (
            self.layer == 50
            or type(self.boss_id) is not int
            or not 0 < self.boss_id < 2**31
            or not isinstance(self.doors, tuple)
            or len(self.doors) != 2
            or not all(isinstance(d, Door) for d in self.doors)
            or self.doors[0].object_id == self.doors[1].object_id
        ):
            raise ValueError("Expected a boss and two distinct doors below the final layer")

    @classmethod
    def parse(cls, raw):
        """Require a complete branch or a destination with no onward routes."""
        if not isinstance(raw, dict):
            raise ValueError("Invalid solo floor")
        try:
            if "doors" not in raw:
                return cls(**raw)
            if not isinstance(raw["doors"], list) or len(raw["doors"]) != 2:
                raise ValueError("Expected two solo floor doors")
            return cls(**(raw | {"doors": tuple(Door(**door) for door in raw["doors"])}))
        except TypeError as error:
            raise ValueError("Invalid solo floor fields") from error

    def season_snapshot(self, level):
        """Describe a fresh local challenge with empty current and best records."""
        rank_group = min(level // 100 + 1, 8)
        empty = integer(1, 0)
        return (
            integer(1, 18)
            + blob(2, empty)
            + blob(3, empty)
            + integer(4, self.season_id)
            + integer(5, rank_group)
            + integer(6, 0)
        )

    def sync(self):
        """Encode the current layer and region on initial entry and reconnect."""
        return integer(1, 1) + blob(2, integer(1, self.layer) + integer(3, self.region))

    def choices(self, scenes):
        """Advertise each destination region with its source-side object and position."""
        payload = bytearray()
        for index, door in enumerate(self.doors, 1):
            region = scenes[door.scene_class].solo_floor.region
            coords = b"".join(real(tag, value) for tag, value in enumerate(door.position, 3))
            payload.extend(blob(index, integer(1, region) + integer(2, door.object_id) + coords))
        return bytes(payload)

    def choose(self, payload):
        """Accept exactly one door index, including a packed one-element list."""
        try:
            fields = list(scalar_fields(payload))
        except (IndexError, ValueError):
            return None
        values = dict(fields)
        if len(fields) != 2 or values.get(1) != 1 or 2 not in values:
            return None
        index = values[2]
        if isinstance(index, bytes):
            if len(index) != 1:
                return None
            index = index[0]
        return self.doors[index] if index < len(self.doors) else None
