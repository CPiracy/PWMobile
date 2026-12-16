"""Describe authored, per-character routes between solo event floors."""

from dataclasses import dataclass

from google.protobuf.unknown_fields import UnknownFieldSet

from pwm.protocol.catalog import command_type, request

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
        return command_type(SYNC)(
            f1=18, f2={"f1": 0}, f3={"f1": 0}, f4=self.season_id, f5=rank_group, f6=0
        ).SerializeToString()

    def sync(self):
        """Encode the current layer and region on initial entry and reconnect."""
        return command_type(SYNC)(f1=1, f2={"f1": self.layer, "f3": self.region}).SerializeToString()

    def choices(self, scenes):
        """Advertise each destination region with its source-side object and position."""
        if not self.doors:
            return b""
        packet = command_type(DOORS)()
        for target, door in zip((packet.f1, packet.f2), self.doors, strict=True):
            target.f1 = scenes[door.scene_class].solo_floor.region
            target.f2 = door.object_id
            target.f3, target.f4, target.f5 = door.position
        return packet.SerializeToString()

    def choose(self, payload, *, decoded=None):
        """Accept a single door. Packing a one-byte index adds exactly one length byte."""
        if decoded is None:
            decoded = request(REQUEST, payload)
        if decoded is None or UnknownFieldSet(decoded) or len(payload) > decoded.ByteSize() + 1:
            return None
        values = {field.number: value for field, value in decoded.ListFields()}
        indexes = values.get(2, ())
        if values.get(1) != 1 or len(indexes) != 1:
            return None
        index = indexes[0]
        return self.doors[index] if 0 <= index < len(self.doors) else None
