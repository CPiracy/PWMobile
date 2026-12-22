"""Advance test-world deadlines independently of host time and transport timers."""

import os
from time import monotonic, sleep, time


def soak_enabled():
    """Report whether acceptance scenarios should use real-time pacing.

    Returns:
        True for an explicit soak run.

    Raises:
        ValueError: The mode is neither zero nor one.
    """
    mode = os.environ.get("PWM_ACCEPTANCE_SOAK", "0")
    if mode not in ("0", "1"):
        raise ValueError("PWM_ACCEPTANCE_SOAK must be 0 or 1")
    return mode == "1"


class AcceptanceClock:
    """Expose a shared wall clock to each server started by a scenario."""

    def __init__(self):
        """Select virtual time by default or real elapsed time for an explicit soak.

        Raises:
            ValueError: The mode is neither zero nor one.
        """
        self.soak = soak_enabled()
        self._now = time() if self.soak else int(time())
        self._start = monotonic()

    def __call__(self):
        """Read the current world time.

        Returns:
            Seconds since the Unix epoch.
        """
        return self._now + (monotonic() - self._start) if self.soak else self._now

    def until(self, target):
        """Reach an absolute timestamp without rewinding a late caller.

        Args:
            target: Requested world time in seconds since the Unix epoch.
        """
        if self.soak:
            remaining = target - self()
            if remaining > 0:
                sleep(remaining)
        else:
            self._now = max(self._now, target)
