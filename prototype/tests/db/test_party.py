"""Check party lifecycle invariants using a regular SQLAlchemy session."""

from types import SimpleNamespace

from sqlalchemy.orm import Session

from pwm.api.local_world import LocalWorldServer
from pwm.db.accounts import Character
from pwm.game import local_party as party


def test_party_rollback(tmp_path):
    """Restore leadership, pending invitations and the rally on a failed transfer."""
    with LocalWorldServer(tmp_path / "party.db", port=0, allow_registration=True) as world:
        with Session(world.account_store.engine) as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            for key, name in enumerate(("Aster", "Beryl", "Cedar"), 1):
                database.add(Character(id=key, name=name, name_key=name.lower(), account_id=name))
            database.flush()
            team_id = party.invite(database, 1, 3, 10)
            party.request_join(database, 2, team_id, 11)
            request = party.snapshot(database, 1, 12)["join_requests"][0]
            party.respond_to_join_request(database, 1, request["id"], 12, True)
            location = SimpleNamespace(now=13, data={"scene": "town", "instance": None, "position": [5, 6]})
            party.publish_rally(database, 1, location)
            state = party.snapshot(database, 1, 14)
            database.commit()

            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            party.transfer_leadership(database, 1, 2, state["membership_id"])
            assert party.snapshot(database, 3, 15)["invitations"] == []
            assert party.active_rally(database, team_id, 15) is None
            assert party.party_for(database, 2)["leadership_revision"] == 1
            database.rollback()

            assert party.snapshot(database, 1, 15) == state
            assert party.active_rally(database, team_id, 15)["position"] == [5, 0, 6]
            assert party.party_for(database, 2)["leadership_revision"] == 0


def test_match_rechecks_each_candidate_and_releases_readers(monkeypatch):
    """Use one new snapshot per check and close all readers before the admission writer."""
    from contextlib import contextmanager

    from pwm.game import global_party_matches as matches
    from pwm.game.local_match_queue import PartyEntry

    lobby = (9, 0)
    handlers = [SimpleNamespace(role_id=role) for role in (1, 4)]
    peers = {handler.role_id: (handler, SimpleNamespace(room=lobby)) for handler in handlers}
    readers = []
    calls = []

    @contextmanager
    def transaction():
        """Require independent, non-overlapping reads of the two parties.

        Yields:
            A marker identifying the current reader until its context exits.
        """
        assert not readers
        database = object()
        readers.append(database)
        try:
            yield database
        finally:
            readers.pop()

    def snapshot(database, leader, peers, room):
        """Record which reader checked each leader before admission.

        Args:
            database: Marker for the only active reader.
            leader: First role ID in the candidate party.
            peers: Connected players supplied by the matcher.
            room: Lobby shared by the candidates.

        Returns:
            A three-member party for the requested leader.
        """
        assert readers == [database]
        calls.append((database, leader))
        return PartyEntry(leader, 0, tuple((key, str(key)) for key in range(leader, leader + 3)), room)

    def admit(server, peers, first, second):
        """Check that both readers have closed before accepting a match.

        Args:
            server: Test server coordinating the queue.
            peers: Connected players available for admission.
            first: First candidate party.
            second: Opposing candidate party.

        Returns:
            True after recording both lists of role IDs.
        """
        assert not readers
        calls.append((None, (first.role_ids, second.role_ids)))
        return True

    world = SimpleNamespace(transaction=transaction, clock=lambda: 0)
    server = SimpleNamespace(team_peers=lambda: peers, cuju_lobby=SimpleNamespace(class_id=9), world=world)
    queue = matches.PartyMatches()
    monkeypatch.setattr(matches, "snapshot", snapshot)
    monkeypatch.setattr(matches.local_round, "has_active_round", lambda database, roles, now: False)
    monkeypatch.setattr(queue, "admit", admit)
    for handler in handlers:
        queue.signup(server, handler)
    assert [leader for _, leader in calls] == [1, 1, 4, 1, 4, ((1, 2, 3), (4, 5, 6))]
    assert len({database for database, _ in calls[:-1]}) == 5
