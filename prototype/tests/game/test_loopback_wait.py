"""Check that background traffic cannot hide a missing test response."""

import json
import socket
from contextlib import nullcontext, redirect_stdout
from functools import partial
from io import StringIO
from unittest.mock import Mock

import acceptance_starts
import loopback_client
import pytest
import test_global_game as fixture
import test_tcp_instance_signal
from acceptance_starts import acceptance_connection, check_vitals, finish_connection, wait_for

from pwm.game.global_game import GlobalGameServer


@pytest.mark.parametrize("receive", [wait_for, test_tcp_instance_signal.TcpInstanceSignalTest().wait_fields])
def test_unrelated_updates_do_not_renew_the_wait(monkeypatch, receive):
    """Stop when the response is late even if other packets keep arriving.

    Args:
        monkeypatch: Replace the monotonic timer for this test only.
        receive: Acceptance or instance response reader.
    """
    client = Mock()
    client.receive.side_effect = [(1, b""), (11, b""), (42, b"")]
    monkeypatch.setattr(loopback_client, "monotonic", Mock(side_effect=[0, 1, 100]))
    with pytest.raises(TimeoutError, match="42"):
        receive(client, 42)
    client.send.assert_called_once_with(2)
    assert client.receive.call_count == 2


def test_packet_wait_uses_the_shared_deadline_instead_of_the_connect_timeout(monkeypatch):
    """Allow a five-second response inside the existing ten-second wait.

    Args:
        monkeypatch: Simulated monotonic clock for an isolated slow response.
    """
    client = Mock()
    timeout = 3

    def change_timeout(seconds):
        nonlocal timeout
        timeout = seconds

    def receive():
        if timeout < 5:
            raise TimeoutError("premature socket timeout")
        return 42, b""

    client.socket.gettimeout.side_effect = lambda: timeout
    client.socket.settimeout.side_effect = change_timeout
    client.receive.side_effect = receive
    monkeypatch.setattr(loopback_client, "monotonic", Mock(side_effect=[0, 5]))
    assert wait_for(client, 42) == {}
    assert timeout == 3
    client.receive.assert_called_once()


@pytest.mark.parametrize("opcode", [10049, 11370])
def test_unexpected_updates_still_interrupt_entry(opcode):
    """Fail on a correction or a repeated introduction before a valid response.

    Args:
        opcode: Unexpected response during acceptance.
    """
    client = Mock()
    client.receive.side_effect = [(opcode, b""), (42, b"")]
    with pytest.raises(AssertionError):
        wait_for(client, 42)
    assert client.receive.call_count == 1


def test_heartbeat_timeout_does_not_restart_on_updates(monkeypatch):
    """Stop collecting replies when the heartbeat acknowledgement is missing.

    Args:
        monkeypatch: Replace the monotonic timer locally.
    """
    client = Mock()
    client.receive.side_effect = [(11, b""), (11, b""), (2, b"")]
    monkeypatch.setattr(loopback_client, "monotonic", Mock(side_effect=[0, 1, 100]))
    with pytest.raises(TimeoutError, match="heartbeat"):
        test_tcp_instance_signal.TcpInstanceSignalTest().replies(client)
    assert client.receive.call_count == 2


def test_partial_attributes_share_a_single_deadline(monkeypatch):
    """Reject late stats even when the server keeps sending the role alone.

    Args:
        monkeypatch: Replace the monotonic timer locally.
    """
    client = Mock()
    role = loopback_client.integer(1, 42)
    client.receive.side_effect = [(12432, role), (12432, role), (12432, role + loopback_client.integer(2, 1))]
    monkeypatch.setattr(loopback_client, "monotonic", Mock(side_effect=[0, 1, 100]))
    with pytest.raises(TimeoutError, match="12432"):
        check_vitals(client, 42, {"max_hp": 1, "max_mp": 1})
    assert client.receive.call_count == 2


def test_finish_connection_drains_after_fin_without_replying_to_late_heartbeat():
    """Confirm queued requests, half-close, then consume all remaining responses."""
    client = Mock()
    client.socket.gettimeout.return_value = 3
    client.receive.side_effect = [(2, b""), (1, b""), (12432, b""), None]
    finish_connection(client)
    client.send.assert_called_once_with(1)
    client.socket.shutdown.assert_called_once_with(socket.SHUT_WR)
    assert client.receive.call_count == 4
    waits = [call.args[0] for call in client.socket.settimeout.call_args_list]
    assert waits[:2] == [10, 3]
    assert all(0 < seconds <= 3 for seconds in waits[2:])


@pytest.mark.parametrize("opcode", [10049, 11370])
def test_finish_connection_rejects_late_unexpected_updates(opcode):
    """Apply the existing acceptance checks also after the final heartbeat."""
    client = Mock()
    client.socket.gettimeout.return_value = 3
    client.receive.side_effect = [(2, b""), (opcode, b""), None]
    with pytest.raises(AssertionError):
        finish_connection(client)
    assert client.receive.call_count == 2


@pytest.mark.parametrize("error", [ConnectionResetError("reset"), TimeoutError("timeout"), EOFError("short frame")])
def test_finish_connection_propagates_transport_errors(error):
    """Do not label a reset, stalled read or truncated frame as an orderly EOF."""
    client = Mock()
    client.socket.gettimeout.return_value = 3
    client.receive.side_effect = [(2, b""), error]
    with pytest.raises(type(error), match=str(error)):
        finish_connection(client)


def test_finish_connection_requires_the_final_heartbeat():
    """Reject a connection closed before the final request is confirmed."""
    client = Mock()
    client.receive.return_value = None
    with pytest.raises(AssertionError, match="Disconnected while waiting for 2"):
        finish_connection(client)
    client.socket.shutdown.assert_not_called()


def test_finish_connection_has_one_drain_deadline(monkeypatch):
    """Continuous late frames cannot prolong the closing drain indefinitely."""
    client = Mock()
    client.socket.gettimeout.return_value = 3
    client.receive.side_effect = [(2, b""), (1, b""), (12432, b""), None]
    monkeypatch.setattr(acceptance_starts, "monotonic", Mock(side_effect=[0, 1, 100]))
    with pytest.raises(TimeoutError, match="draining"):
        finish_connection(client)
    assert client.receive.call_count == 2


def test_finish_connection_rejects_an_eof_past_the_drain_deadline(monkeypatch):
    """Reject even an orderly EOF when it arrived after the shared deadline."""
    client = Mock()
    client.socket.gettimeout.return_value = 3
    client.receive.side_effect = [(2, b""), None]
    monkeypatch.setattr(acceptance_starts, "monotonic", Mock(side_effect=[0, 1, 100]))
    with pytest.raises(TimeoutError, match="draining"):
        finish_connection(client)
    assert client.receive.call_count == 2


def test_acceptance_connection_does_not_mask_a_failure_inside_the_test():
    """Leave an existing test failure intact instead of trying to drain its socket."""
    client = Mock()
    case = Mock()
    case.connect.return_value = nullcontext(client)
    with pytest.raises(AssertionError, match="test failure"):
        with acceptance_connection(case, None, "synthetic-ticket"):
            raise AssertionError("test failure")
    client.send.assert_not_called()
    client.socket.shutdown.assert_not_called()


def test_acceptance_connection_finishes_real_queued_scene_responses(tmp_path):
    """Read queued initial scene responses and close a real isolated TCP connection."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "drain.sqlite3"
    output = StringIO()
    with redirect_stdout(output), case.serve(game_factory=partial(GlobalGameServer, scene_players=True)) as (web, game):
        with acceptance_connection(case, game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "DrainedRole")
        assert [row["id"] for row in game.roles("local")] == [role]
    events = [json.loads(line) for line in output.getvalue().splitlines() if line.startswith("{")]
    assert not [entry for entry in events if entry["event"] == "game_session_closed"]
