"""Write local server events as JSON lines."""

import datetime
import json
from threading import Lock
from time import monotonic


def record(kind, **fields):
    """Write one timestamped event with its structured fields."""
    now = datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
    print(json.dumps({"time": now, "event": kind, **fields}, ensure_ascii=True), flush=True)


class RequestDiagnostics:
    """Emit bounded request outcomes shared by all sessions of a game listener."""

    def __init__(self):
        """Start a new empty interval for refusal events."""
        self.lock = Lock()
        self.until = 0
        self.seen = set()
        self.unsupported = {}
        self.overflow = 0

    def flush_due(self, *, closing=False):
        """Publish the last command counts even if no more requests arrive.

        Args:
            closing: End the current window when the listener stops.
        """
        with self.lock:
            if closing or monotonic() >= self.until:
                self._finish_window()

    def _finish_window(self):
        """Emit one reserved summary and release all counters under the listener lock."""
        if self.unsupported:
            record("game_unsupported_commands", counts=self.unsupported, overflow=self.overflow)
            self.unsupported = {}
            self.overflow = 0
        self.seen.clear()
        self.until = 0

    def report(self, operation, result, *, reason=None, transition=None, unsupported=None, proximity=None):
        """Report a distinct outcome, up to 20 events per 60 seconds.

        Args:
            operation: A trusted operation label, independent of request fields.
            result: The outcome of the request.
            reason: A fixed description of the reason the request was refused.
            transition: The state change caused by the request, when known.
            unsupported: Numeric command without a handler to count for this window.
            proximity: Optional server-measured distance and required radius for a refused contact.
        """
        with self.lock:
            now = monotonic()
            if now >= self.until:
                self._finish_window()
                self.until = now + 60
            if unsupported is not None and len(self.seen) < 20:
                if unsupported in self.unsupported or len(self.unsupported) < 20:
                    self.unsupported[unsupported] = self.unsupported.get(unsupported, 0) + 1
                else:
                    self.overflow += 1
            key = (operation, result, reason, transition)
            if key in self.seen or len(self.seen) + bool(self.unsupported) >= 20:
                return
            self.seen.add(key)
            record(
                f"game_request_{result}",
                operation=operation,
                result=result,
                **({"reason": reason} if reason is not None else {}),
                **({"transition": transition} if transition is not None else {}),
                **({"distance": round(proximity[0], 5), "radius": proximity[1]} if proximity else {}),
            )
