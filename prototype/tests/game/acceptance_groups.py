"""Check two independent parties against a controlled room deadline or a real-clock soak."""

import os
import socket
from contextlib import ExitStack
from dataclasses import replace

import pytest
import test_tcp_instance_signal as party
from acceptance_clock import AcceptanceClock
from acceptance_starts import acceptance_connection, finish_connection
from protocol.fixture_fields import integer

from pwm.api.local_world import SESSION_SECONDS
from pwm.db import visits
from pwm.game.global_phoenix import DESTINATION, SOURCE


def test_party_victory_and_expiry(tmp_path):
    """Keep the other group active until expiry and recover an offline player.

    Advance the wall clock directly by default, keeping the reconnect and
    expiration checks at the corresponding virtual times. Enable real waiting
    with PWM_ACCEPTANCE_SOAK=1 to exercise long-lived connections.

    Args:
        tmp_path: Private directory for the disposable acceptance database.
    """
    case = party.TcpInstanceSignalTest()
    case.database = tmp_path / "groups.sqlite3"
    seconds = int(os.environ.get("PWM_ACCEPTANCE_ROOM_SECONDS", "15"))
    clock = AcceptanceClock()
    if seconds <= 0 or (clock.soak and seconds <= 3):
        pytest.fail("Use a positive room duration (more than three seconds for a soak)")
    deadline = int(clock()) + seconds
    with (
        case.two_live_parties(named=False, deadline=deadline, clock=clock) as (web, game, clients, _, origins),
        ExitStack() as connections,
    ):
        source = game.scenes[SOURCE]
        assert game.transfer_role("user4", 5, 91)
        case.assign(clients[5], replace(game.scenes[91], instance=38))
        clients[1].send(12890, integer(1, 9212) + integer(2, 9210))
        for role in (1, 2, 3):
            assert case.wait_fields(clients[role], 11977)[1] == 1
            case.wait_fields(clients[role], 10408)
            clients[role].send(10449)
            case.assign(clients[role], source)
        clients[6].socket.shutdown(socket.SHUT_RDWR)
        cycles = 0
        interval = SESSION_SECONDS * 0.75
        reconnect_at = deadline - seconds + interval if seconds >= SESSION_SECONDS - 5 else deadline
        rooms = {key: replace(game.scenes[scene], instance=38) for key, scene in ((4, DESTINATION), (5, 91))}

        def check_active():
            """Verify live players receive no new outcome and the other room remains active."""
            for role in range(1, 6):
                assert 11977 not in dict(case.replies(clients[role]))
            for role in (4, 5):
                assert game.role(f"user{role - 1}", role)["scene_instance"] == 38

        while deadline - clock() > (3 if clock.soak else 1):
            if clock() >= reconnect_at:
                reconnect_at = clock() + interval
                for role in range(1, 6):
                    clients[role].socket.shutdown(socket.SHUT_RDWR)
                connections.close()
                for role in range(1, 6):
                    account = party.PARTY_ACCOUNTS[f"user{role - 1}"]
                    client = connections.enter_context(case.connect(game, case.ticket(web, account)[1]))
                    clients[role] = client
                    case.take(client, 10003)
                    client.send(11271, integer(1, role))
                    case.assign(client, rooms.get(role, source))
                print(f"Reconnected five players, {deadline - clock():.1f} seconds left", flush=True)
            check_active()
            cycles += 1
            if clock.soak:
                if cycles % 60 == 0:
                    print(f"{cycles} checks, {deadline - clock():.1f} seconds left", flush=True)
                clock.until(min(clock() + 5, reconnect_at, deadline - 2))
            else:
                clock.until(min(reconnect_at, deadline - 1))
        if clock.soak:
            assert cycles > 0
            clock.until(deadline + 0.5)
        else:
            check_active()
            assert game.group_copy_result("user3", 4)["status"] == "active"
            clock.until(deadline)
        for role in (4, 5):
            result = case.wait_fields(clients[role], 11977)
            assert (result[1], result[2]) == (0, DESTINATION)
            clients[role].send(10449)
            case.assign(clients[role], source)
        with acceptance_connection(case, game, case.ticket(web, party.PARTY_ACCOUNTS["user5"])[1]) as returning:
            case.take(returning, 10003)
            returning.send(11271, integer(1, 6))
            case.assign(returning, source)
        for role, point in origins.items():
            saved = game.role(f"user{role - 1}", role)
            assert tuple(saved[axis] for axis in "xyz") == point
            with web.transaction() as database:
                assert visits.current(database, role) is None
        for role in range(1, 6):
            finish_connection(clients[role])
