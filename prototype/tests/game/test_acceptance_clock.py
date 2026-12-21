"""Check the deadline driver without waiting for elapsed hours."""

from unittest.mock import patch

import pytest
from acceptance_clock import AcceptanceClock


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
