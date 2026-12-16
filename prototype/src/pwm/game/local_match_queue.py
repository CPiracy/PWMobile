"""Match pairs of verified three-player parties in arrival order."""

from collections.abc import Callable
from dataclasses import dataclass, field, replace


WAIT_SECONDS = 120


@dataclass(frozen=True)
class PartyEntry:
    """Hold a party snapshot with its leader first in membership order."""

    party_id: int
    revision: int
    members: tuple[tuple[int, str], ...]
    lobby: tuple[int, int]
    connections: tuple[object, ...] = ()
    deadline: float = field(default=0, compare=False)

    @property
    def role_ids(self) -> tuple[int, ...]:
        """Extract role IDs in membership order.

        Returns:
            The party's ordered role IDs.
        """
        return tuple(role_id for role_id, _ in self.members)


class MatchQueue:
    """Keep waiting party snapshots in insertion order under the caller's lock."""

    def __init__(self):
        """Initialize an empty queue."""
        self._waiting: dict[int, PartyEntry] = {}

    def offer(
        self,
        entry: PartyEntry,
        now: float,
        valid: Callable[[PartyEntry], bool],
        admit: Callable[[PartyEntry, PartyEntry], bool],
    ) -> bool:
        """Offer a party to the oldest valid and compatible waiting party.

        Keep the caller's lock throughout validation and admission. An identical
        offer retains its place and deadline. Admission consumes the waiting
        snapshot only after success, so a failed admission can be retried.

        Args:
            entry: Snapshot of the party requesting a match.
            now: Current time in seconds from the caller's clock.
            valid: Whether the snapshot still describes an eligible party.
            admit: Attempt to admit the waiting and incoming parties in that order.

        Returns:
            Whether the admission callback succeeded.
        """
        self._waiting = {
            party_id: waiting
            for party_id, waiting in self._waiting.items()
            if now < waiting.deadline and valid(waiting)
        }
        roles = set(entry.role_ids)
        if len(entry.members) != 3 or len(roles) != 3 or not valid(entry):
            return False

        existing = self._waiting.get(entry.party_id)
        if existing is not None:
            if existing == entry:
                return False
            del self._waiting[entry.party_id]

        for waiting in self._waiting.values():
            if waiting.lobby == entry.lobby and roles.isdisjoint(waiting.role_ids):
                if admit(waiting, entry):
                    del self._waiting[waiting.party_id]
                    return True
                return False

        self._waiting[entry.party_id] = replace(entry, deadline=now + WAIT_SECONDS)
        return False
