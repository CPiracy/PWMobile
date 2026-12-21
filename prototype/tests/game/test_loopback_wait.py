"""Check that background traffic cannot hide a missing test response."""

from unittest.mock import Mock

import loopback_client
import pytest
import test_tcp_instance_signal
from acceptance_starts import check_vitals, wait_for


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
