"""Voluntary Global duel invitations and the preparation packet."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pwm.game.global_inventory import positive_item_integer
from pwm.protocol.catalog import command_type, unsigned_arguments

if TYPE_CHECKING:
    from pwm.game.global_game import ScenePlayer


START_DUEL = 10117
DUEL_STATE = 10351
DUEL_INVITATION = 11844
DUEL_REPLY = 12117
VISIBLE_HP_FIELD = 38
OPEN_DUEL_FIELD = 1492
OPEN_DUEL_LEVEL_FIELD = 1495
OPEN_DUEL_LEVEL = 15
REPLY_GRACE_SECONDS = 2
ACCEPT = 0
DECLINE = 1
SHOW_COUNTDOWN = 0
START_FIGHT = 1
END_FIGHT = 2


@dataclass(frozen=True)
class DuelTiming:
    confirm_seconds: int
    prepare_seconds: int
    fight_seconds: int | None = None
    hit_damage: int | None = None

    def __post_init__(self):
        """Validate duel intervals and require a timed fight for practice damage."""
        if (
            not positive_item_integer(self.confirm_seconds)
            or type(self.prepare_seconds) is not int
            or not 1 <= self.prepare_seconds < 60
            or (self.fight_seconds is not None and not positive_item_integer(self.fight_seconds))
            or (
                self.hit_damage is not None
                and (self.fight_seconds is None or not positive_item_integer(self.hit_damage))
            )
        ):
            raise ValueError("Invalid Global duel timing")

    @classmethod
    def parse(cls, config):
        if (
            not isinstance(config, dict)
            or not {"confirm_seconds", "prepare_seconds"} <= config.keys()
            or config.keys() - cls.__dataclass_fields__.keys()
        ):
            raise ValueError("Invalid Global duel timing")
        return cls(**config)


@dataclass(frozen=True)
class DuelPair:
    challenger: "ScenePlayer"
    recipient: "ScenePlayer"
    deadline: float
    phase: int | None = None
    fight_seconds: int | None = None
    hit_target: "ScenePlayer | None" = None


@dataclass(frozen=True)
class DuelHealth:
    """Keep the saved health to check at delivery, or request the live baseline."""

    account_id: str
    role_id: int
    before: int | None = None


class Duels:
    """Keep one invitation or duel per participant under the connection lock."""

    def __init__(self):
        self.pairs = {}
        self.reply_deadlines = {}

    def active(self, player, now):
        pair = self.pairs.get(player)
        if pair is not None and pair.deadline <= now and (pair.phase is None or pair.fight_seconds is None):
            self.discard(player, expect_reply=True)
            return None
        return pair

    def awaiting_reply(self, player, now):
        if self.reply_deadlines.get(player, now) > now:
            return True
        self.reply_deadlines.pop(player, None)
        return False

    def take_invitation(self, player, now):
        pair = self.active(player, now)
        self.reply_deadlines.pop(player, None)
        if pair is None or pair.phase is not None or pair.recipient is not player:
            return None
        self.discard(player)
        return pair

    def detach(self, player):
        pair = self.pairs.get(player)
        self.discard(player, expect_reply=pair is not None and pair.challenger is player)
        self.reply_deadlines.pop(player, None)
        return pair if pair is not None and pair.phase == START_FIGHT else None

    def advance(self, now):
        """Advance opted-in preparation and fight deadlines once."""
        updates = []
        for pair in tuple(dict.fromkeys(self.pairs.values())):
            if pair.fight_seconds is None or pair.deadline > now:
                continue
            if pair.phase == SHOW_COUNTDOWN:
                active = DuelPair(
                    pair.challenger,
                    pair.recipient,
                    now + pair.fight_seconds,
                    phase=START_FIGHT,
                    fight_seconds=pair.fight_seconds,
                )
                self.reserve(active)
                updates.append((active, START_FIGHT))
            elif pair.phase == START_FIGHT:
                self.discard(pair.challenger)
                updates.append((pair, END_FIGHT))
        return updates

    def reserve(self, pair):
        self.pairs[pair.challenger] = self.pairs[pair.recipient] = pair

    def discard(self, player, *, expect_reply=False):
        if (pair := self.pairs.get(player)) is not None:
            del self.pairs[pair.challenger], self.pairs[pair.recipient]
            if expect_reply and pair.phase is None:
                self.reply_deadlines[pair.recipient] = pair.deadline + REPLY_GRACE_SECONDS


def duel_argument(message, payload, *, decoded=None):
    """Validate the target of an invitation or the decision on a pending duel.

    Args:
        message: Command for a duel invitation or reply.
        payload: Unmasked Protobuf payload.
        decoded: Model supplied by the dispatcher.

    Returns:
        The opponent ID or reply value, or None if the argument is invalid.
    """
    if message not in (START_DUEL, DUEL_REPLY):
        return None
    args = unsigned_arguments(message, payload, 1, decoded=decoded)
    if not args:
        return None
    value = args[0]
    if (message == START_DUEL and 0 < value < 2**63) or (message == DUEL_REPLY and value in (ACCEPT, DECLINE)):
        return value
    return None


def invitation_packet(challenger, confirmation_seconds):
    """Send the challenger's identity and the time allowed for a reply.

    Args:
        challenger: Character offering the duel.
        confirmation_seconds: Length of the invitation in seconds.

    Returns:
        Serialized invitation to the challenged player.
    """
    return command_type(DUEL_INVITATION)(
        f1=challenger["id"], f2=challenger["name"], f3=confirmation_seconds
    ).SerializeToString()


def preparation_packet(opponent_id, deadline):
    """Show the preparation countdown before the duel starts.

    Args:
        opponent_id: Character facing this participant.
        deadline: World time at which preparation ends.

    Returns:
        Serialized countdown for one participant.
    """
    return command_type(DUEL_STATE)(f1=SHOW_COUNTDOWN, f2=opponent_id, f3=deadline).SerializeToString()


def state_packet(state, opponent_id):
    """Describe a duel transition for one participant.

    Args:
        state: Client duel state code.
        opponent_id: Character facing this participant.

    Returns:
        Serialized state change.
    """
    return command_type(DUEL_STATE)(f1=state, f2=opponent_id).SerializeToString()
