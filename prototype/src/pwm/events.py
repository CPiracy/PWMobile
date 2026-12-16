"""Write local server events as JSON lines."""

import datetime
import json


def record(kind, **fields):
    """Write one timestamped event with its structured fields."""
    now = datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
    print(json.dumps({"time": now, "event": kind, **fields}, ensure_ascii=True), flush=True)
