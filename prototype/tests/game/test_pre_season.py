"""Verify the inactive pre-season state through a real local listener."""

import test_global_game as fixture
from loopback_client import integer, pending_packets


def pre_season_replies(client):
    """Collect all pre-season snapshots up to the round-trip boundary.

    Args:
        client: Connected character or role selection screen.

    Returns:
        Ordered response bodies, including duplicates.
    """
    client.send(1)
    replies = []
    for command, payload in pending_packets(client, "pre-season sync"):
        if command == 2:
            break
        if command == 10756:
            replies.append(payload)
        else:
            assert command in (10615, 12261)
    return replies


def test_inactive_pre_season_is_explicit_once_per_entry_and_on_refresh(tmp_path):
    """Close the inactive event on creation, reselection, and a fresh login on the next day.

    Args:
        tmp_path: Persistent world database across listener restarts.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "calendar.sqlite3"
    closed = integer(1, 0) + integer(2, 0)
    refresh = integer(1, 1) + integer(2, 0)
    for visit in ("new", "restart"):
        with case.serve() as (web, game):
            current = 1797879300 if visit == "new" else 1797965700
            web.clock = lambda: current
            _, ticket = case.ticket(web, fixture.TEST_KEY)
            with case.connect(game, ticket) as client:
                case.take(client, 10003)
                client.send(12721, refresh)
                assert pre_season_replies(client) == []
                for entry in ("enter", "reselect"):
                    if visit == "new" and entry == "enter":
                        role = case.create(client, "WinterGuest")
                    else:
                        client.send(11271, integer(1, role))
                        assert case.take(client, 12354) == {1: 0, 2: role}
                    case.read_scene(client, role)
                    client.send(12721, refresh)
                    assert pre_season_replies(client) == []
                    client.send(10276, integer(1, 1))
                    assert pre_season_replies(client) == [closed]
                    client.send(10276, integer(1, 1))
                    assert pre_season_replies(client) == []
                    for query in (refresh, integer(1, 1)):
                        client.send(12721, query)
                        assert pre_season_replies(client) == [closed]
                    for request in (b"", integer(1, 2), integer(1, 1) + integer(2, 3), refresh + integer(2, 0)):
                        client.send(12721, request)
                        assert pre_season_replies(client) == []
                    client.send(11386, integer(1, 2))
                    assert case.take(client, 12737) == {1: 2}
                    client.send(12721, refresh)
                    assert pre_season_replies(client) == []
