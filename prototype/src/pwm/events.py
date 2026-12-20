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

    def report(self, operation, result, *, reason=None, transition=None):
        """Report a distinct outcome, up to 20 events per 60 seconds.

        Args:
            operation: A trusted operation label, independent of request fields.
            result: The outcome of the request.
            reason: A fixed description of the reason the request was refused.
            transition: The state change caused by the request, when known.
        """
        with self.lock:
            now = monotonic()
            if now >= self.until:
                self.seen.clear()
                self.until = now + 60
            key = (operation, result, reason, transition)
            if key in self.seen or len(self.seen) >= 20:
                return
            self.seen.add(key)
            record(
                f"game_request_{result}",
                operation=operation,
                result=result,
                **({"reason": reason} if reason is not None else {}),
                **({"transition": transition} if transition is not None else {}),
            )
