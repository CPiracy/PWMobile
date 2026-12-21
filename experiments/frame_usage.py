#!/usr/bin/env python3
"""Summarize measured frame requests and usage from a local JSON Lines journal."""

import argparse
import json
from collections import Counter
from decimal import Decimal, localcontext
from pathlib import Path, PurePosixPath, PureWindowsPath

METRICS = ("input_tokens", "output_tokens", "cost_usd")
COUNTERS = (
    "request_count",
    "frame_occurrences",
    "distinct_frames",
    "repeated_frame_occurrences",
    "distinct_pixel_frames",
    "repeated_pixel_frame_occurrences",
)


def load_frames(manifest):
    """Read and validate the relative capture paths and their representatives.

    Args:
        manifest: Path to the deduplication report.

    Returns:
        Mapping from capture paths to paths of their pixel-identical representatives.

    Raises:
        ValueError: A mapping entry is invalid or a representative is inconsistent.
    """
    frames = json.loads(manifest.read_text(encoding="utf-8"))["frames"]
    if not isinstance(frames, dict):
        raise ValueError("Manifest frames must be a mapping")
    for name in frames:
        path = PurePosixPath(name)
        if (
            not path.parts
            or path.is_absolute()
            or PureWindowsPath(name).drive
            or path.as_posix() != name
            or ".." in path.parts
            or any(part.casefold() == "review" for part in path.parts[:-1])
        ):
            raise ValueError(f"Invalid relative path in manifest: {name}")
    for name, representative in frames.items():
        if (
            not isinstance(representative, str)
            or frames.get(representative) != representative
        ):
            raise ValueError(
                f"Invalid representative in manifest for {name}: {representative}"
            )
    return frames


def read_usage(record, field):
    """Validate the measured value of one optional usage field.

    Args:
        record: One JSON request record.
        field: Usage metric name.

    Returns:
        Nonnegative integer token count, nonnegative finite Decimal cost, or None.

    Raises:
        ValueError: A reported usage value is invalid.
    """
    value = record.get(field)
    if value is None:
        return None
    if field == "cost_usd":
        if type(value) is int or (isinstance(value, Decimal) and value.is_finite()):
            if value >= 0:
                return Decimal(value)
    elif type(value) is int and value >= 0:
        return value
    raise ValueError(f"Invalid measured {field}: {value!r}")


def summarize(frames, journal):
    """Count actual requests, occurrences and measured usage for a capture series.

    Decimal cost totals are serialized as strings to preserve decimal precision.
    Totals are unknown when any request lacks a measurement for that metric.

    Args:
        frames: Mapping of original paths to their pixel representatives.
        journal: Optional path to the JSON Lines request journal.

    Returns:
        A JSON-compatible report of actual requests, frame counts and usage coverage.

    Raises:
        ValueError: A journal request has a duplicate ID, unknown frame or invalid usage.
    """
    if journal is None:
        return dict.fromkeys(COUNTERS) | {
            "usage": {
                field: {"total": None, "covered_requests": None} for field in METRICS
            }
        }

    requests = set()
    occurrences = Counter()
    coverage = dict.fromkeys(METRICS, 0)
    totals = {"input_tokens": 0, "output_tokens": 0, "cost_usd": Decimal(0)}
    with journal.open(encoding="utf-8") as source:
        for line_number, line in enumerate(source, 1):
            record = json.loads(line, parse_float=Decimal, parse_constant=Decimal)
            if not isinstance(record, dict):
                raise ValueError(f"Expected a request object on line {line_number}")
            request_id = record.get("request_id")
            if (
                not isinstance(request_id, str)
                or not request_id.strip()
                or request_id in requests
            ):
                raise ValueError(
                    f"Invalid or repeated request_id on line {line_number}: {request_id!r}"
                )
            references = record.get("frames")
            if not isinstance(references, list):
                raise ValueError(f"Expected a list of frames on line {line_number}")
            for name in references:
                if not isinstance(name, str) or name not in frames:
                    raise ValueError(f"Unknown frame on line {line_number}: {name!r}")
            requests.add(request_id)
            occurrences.update(references)
            for field in METRICS:
                value = read_usage(record, field)
                if value is not None:
                    coverage[field] += 1
                    if field == "cost_usd":
                        with localcontext() as context:
                            previous = totals[field]
                            lowest_place = min(
                                previous.as_tuple().exponent, value.as_tuple().exponent
                            )
                            highest_place = max(previous.adjusted(), value.adjusted())
                            context.prec = highest_place - lowest_place + 2
                            totals[field] += value
                    else:
                        totals[field] += value

    totals["cost_usd"] = str(totals["cost_usd"])
    request_count = len(requests)
    frame_occurrences = sum(occurrences.values())
    distinct_pixel_frames = len({frames[name] for name in occurrences})
    return {
        "request_count": request_count,
        "frame_occurrences": frame_occurrences,
        "distinct_frames": len(occurrences),
        "repeated_frame_occurrences": frame_occurrences - len(occurrences),
        "distinct_pixel_frames": distinct_pixel_frames,
        "repeated_pixel_frame_occurrences": frame_occurrences - distinct_pixel_frames,
        "usage": {
            field: {
                "total": totals[field] if coverage[field] == request_count else None,
                "covered_requests": coverage[field],
            }
            for field in METRICS
        },
    }


def main():
    """Print the measured usage report as JSON to standard output."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "manifest", type=Path, help="JSON report from deduplicate_frames.py"
    )
    parser.add_argument(
        "--journal", type=Path, help="JSON Lines request log, if available"
    )
    args = parser.parse_args()
    print(json.dumps(summarize(load_frames(args.manifest), args.journal), indent=2))


if __name__ == "__main__":
    main()
