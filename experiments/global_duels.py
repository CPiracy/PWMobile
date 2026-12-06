"""Voluntary Global duel invitations and the preparation packet."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from global_inventory import positive_item_integer
from global_wire import blob, integer, scalar_fields

if TYPE_CHECKING:
    from global_game import ScenePlayer


START_DUEL = 10117
DUEL_STATE = 10351
DUEL_INVITATION = 11844
DUEL_REPLY = 12117
OPEN_DUEL_FIELD = 1492
OPEN_DUEL_LEVEL_FIELD = 1495
OPEN_DUEL_LEVEL = 15
ACCEPT = 0
DECLINE = 1


@dataclass(frozen=True)
class DuelTiming:
    confirm_seconds: int
    prepare_seconds: int

    def __post_init__(self):
        if (not positive_item_integer(self.confirm_seconds) or type(self.prepare_seconds) is not int
                or not 1 <= self.prepare_seconds < 60):
            raise ValueError("Invalid Global duel timing")

    @classmethod
    def parse(cls, config):
        if not isinstance(config, dict) or config.keys() != cls.__dataclass_fields__.keys():
            raise ValueError("Invalid Global duel timing")
        return cls(**config)


@dataclass(frozen=True)
class DuelPair:
    challenger: "ScenePlayer"
    recipient: "ScenePlayer"
    deadline: float
    preparing: bool = False


class Duels:
    """Keep one pending invitation or preparation per participant under the scene lock."""

    def __init__(self):
        self.pairs = {}

    def active(self, player, now):
        pair = self.pairs.get(player)
        if pair is not None and pair.deadline <= now:
            self.discard(player)
            return None
        return pair

    def reserve(self, pair):
        self.pairs[pair.challenger] = self.pairs[pair.recipient] = pair

    def discard(self, player):
        if (pair := self.pairs.get(player)) is not None:
            del self.pairs[pair.challenger], self.pairs[pair.recipient]


def duel_argument(message, payload):
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0}))
    except (IndexError, ValueError):
        return None
    if len(fields) != 1:
        return None
    _, value = fields[0]
    if ((message == START_DUEL and 0 < value < 2**63)
            or (message == DUEL_REPLY and value in (ACCEPT, DECLINE))):
        return value
    return None


def invitation_packet(challenger, confirmation_seconds):
    return (integer(1, challenger["id"]) + blob(2, challenger["name"].encode("utf-8"))
            + integer(3, confirmation_seconds))


def preparation_packet(opponent_id, deadline):
    return integer(1, 0) + integer(2, opponent_id) + integer(3, deadline)
