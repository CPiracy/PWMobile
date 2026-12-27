"""Check the deadline driver without waiting for elapsed hours."""

from unittest.mock import patch

import pytest
from acceptance_clock import AcceptanceClock


def test_fast_guide_walk_sends_every_checked_step_without_real_delays(monkeypatch):
    """Preserve both route segments and the optional real-time walk.

    Args:
        monkeypatch: Test-local selection of virtual and elapsed time.
    """
    from types import SimpleNamespace
    from unittest.mock import Mock, call

    from acceptance_starts import walk_to_guide

    ground = SimpleNamespace(surfaces_at=lambda x, z: (4.0, 7.0))
    scene = SimpleNamespace(spawn=(0, 4, 0), ground=ground, accepts_move=Mock(return_value=True))
    mission = SimpleNamespace(
        action=SimpleNamespace(position=(0.5, 4, 0)),
        turn_in_npc=SimpleNamespace(area=SimpleNamespace(position=(0.5, 4, 0.5))),
    )
    clients = [Mock(), Mock()]
    for soak, client in enumerate(clients):
        monkeypatch.setenv("PWM_ACCEPTANCE_SOAK", str(soak))
        with patch("acceptance_starts.sleep") as wait:
            assert walk_to_guide(client, scene, mission) == (0.5, 4, 0.5)
            assert wait.call_args_list == [call(0.1)] * (4 * soak)
        assert client.send.call_count == 4
    assert scene.accepts_move.call_count == 8
    assert clients[0].send.call_args_list == clients[1].send.call_args_list


@pytest.mark.parametrize("reply", [2, 10049, 11370])
def test_long_starter_walk_checks_responses_during_movement(monkeypatch, reply):
    """Keep long walks within the same request window as other objective walks.

    Args:
        monkeypatch: Test-local virtual clock selection.
        reply: Heartbeat, movement correction, or an unexpected repeated intro.
    """
    from types import SimpleNamespace
    from unittest.mock import Mock, call

    from acceptance_starts import walk_to_guide

    monkeypatch.delenv("PWM_ACCEPTANCE_SOAK", raising=False)
    scene = SimpleNamespace(
        spawn=(0, 4, 0), ground=SimpleNamespace(surfaces_at=lambda x, z: (4.0,)), accepts_move=Mock(return_value=True)
    )
    mission = SimpleNamespace(
        action=SimpleNamespace(position=(10, 4, 0)),
        turn_in_npc=SimpleNamespace(area=SimpleNamespace(position=(10, 4, 9.6))),
    )
    client = Mock()
    client.receive.return_value = (reply, b"")
    if reply != 2:
        with pytest.raises(AssertionError, match="Server corrected|Unexpected introduction"):
            walk_to_guide(client, scene, mission)
        assert scene.accepts_move.call_count == 20
        return
    with patch("acceptance_starts.sleep", side_effect=AssertionError):
        assert walk_to_guide(client, scene, mission) == pytest.approx((10, 4, 9.6))
    packets = client.send.call_args_list
    assert [i for i, packet in enumerate(packets) if packet == call(1)] == [20, 41, 62]
    assert client.receive.call_count == 3
    assert sum(packet.args[0] == 13032 for packet in packets) == scene.accepts_move.call_count == 69


def test_virtual_clock_crosses_a_deadline_without_sleeping(monkeypatch):
    """Advance the world in seconds while the host clock remains untouched.

    Args:
        monkeypatch: Test-local environment overrides.
    """
    monkeypatch.delenv("PWM_ACCEPTANCE_SOAK", raising=False)
    with patch("acceptance_clock.sleep") as wait:
        clock = AcceptanceClock()
        start = clock()
        clock.until(start + 21599)
        assert clock() == start + 21599
        clock.until(start + 21600)
        clock.until(start)
        assert clock() == start + 21600
        wait.assert_not_called()


@pytest.mark.parametrize("adjusted", [25, 175])
def test_explicit_soak_waits_for_only_the_remaining_time(monkeypatch, adjusted):
    """Do not add processing time to a real-clock run.

    Args:
        monkeypatch: Test-local environment overrides.
        adjusted: Host time after a backward or forward clock correction.
    """
    monkeypatch.setenv("PWM_ACCEPTANCE_SOAK", "1")
    with (
        patch("acceptance_clock.time", return_value=100.25) as wall,
        patch("acceptance_clock.monotonic", return_value=10) as elapsed,
        patch("acceptance_clock.sleep") as wait,
    ):
        clock = AcceptanceClock()
        wall.return_value = adjusted
        elapsed.return_value = 12
        assert clock() == 102.25
        clock.until(106.25)
        clock.until(95)
        wait.assert_called_once_with(4)


def test_invalid_soak_switch_fails_explicitly(monkeypatch):
    """Reject ambiguous values instead of running the wrong test mode.

    Args:
        monkeypatch: Test-local environment overrides.
    """
    monkeypatch.setenv("PWM_ACCEPTANCE_SOAK", "maybe")
    with pytest.raises(ValueError, match="PWM_ACCEPTANCE_SOAK"):
        AcceptanceClock()
