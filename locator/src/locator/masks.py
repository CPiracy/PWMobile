"""Mask classification over il2cpp string literals.

The client XOR-ciphers frames with a 32-byte ASCII key. Such keys appear in
``global-metadata.dat`` as 32-character hex string literals. Lowercase 32-hex
literals are MD5-style digests and are ignored. Role (inbound vs outbound) is
not derivable from the literal alone; ``search`` reports candidates and the
operator confirms roles, or ``verify``/``modify --offset`` address a known
slot directly.
"""

from __future__ import annotations

import re

from locator.il2cpp import iter_hex_windows

HEX32 = re.compile(r"[0-9A-Fa-f]{32}")
MASK_LEN = 32


def is_mask(payload: bytes) -> bool:
    """Return True if ``payload`` is a 32-byte ASCII hex string.

    Args:
        payload: A string-literal payload from :func:`iter_literals`.

    Returns:
        True when the payload is exactly 32 ASCII bytes, all hex digits.
    """
    if len(payload) != MASK_LEN:
        return False
    if not all(0x20 <= b < 0x7F for b in payload):
        return False
    try:
        value = payload.decode("ascii")
    except UnicodeDecodeError:
        return False
    return bool(HEX32.fullmatch(value))


def is_upper_mask(payload: bytes) -> bool:
    """Return True if ``payload`` is an uppercase 32-hex mask candidate.

    Lowercase 32-hex literals are treated as digests and excluded.

    Args:
        payload: A string-literal payload.

    Returns:
        True when the payload is a 32-byte uppercase ASCII hex string.
    """
    if not is_mask(payload):
        return False
    return payload.decode("ascii").isupper()


def search_masks(meta: bytes) -> dict[str, str]:
    """Collect uppercase 32-hex mask candidates from the metadata.

    Slides a 32-byte window across the data region, keeps windows that are
    entirely uppercase hex, and deduplicates by value (keeping the smallest
    offset per value). This locates a mask even when embedded in a longer hex
    run. Lowercase windows (MD5-style digests) are skipped. The result is a
    candidate list ordered by offset; consecutive offsets form a chain, and
    :func:`shifts` assigns each entry its position within its chain.

    Args:
        meta: Raw ``global-metadata.dat`` bytes.

    Returns:
        A mapping of absolute-offset hex string (e.g. ``"0x446B8"``) to the
        mask value, one entry per distinct uppercase value at its smallest
        offset, ordered by offset. Offsets are file offsets in the metadata,
        the same address space ``verify`` and ``modify --offset`` use.
    """
    by_value: dict[str, int] = {}
    for abs_off, window in iter_hex_windows(meta, MASK_LEN):
        value = window.decode("ascii")
        if not value.isupper():
            continue
        if value not in by_value or abs_off < by_value[value]:
            by_value[value] = abs_off
    offset_to_value = {off: value for value, off in by_value.items()}
    return {f"0x{off:X}": offset_to_value[off] for off in sorted(offset_to_value)}


def shifts(result: dict[str, str]) -> dict[str, int]:
    """Assign each entry its position within its offset chain.

    A chain is a maximal run of consecutive offsets (each one greater than
    the previous by exactly 1). The first entry of a chain has shift 0; a
    lone entry (no consecutive neighbour) is a chain of one and also has
    shift 0. When the offset gap exceeds 1 the chain breaks and the counter
    resets.

    Args:
        result: Ordered mapping of offset hex string to value, as returned by
            :func:`search_masks`.

    Returns:
        A mapping of the same offset hex strings to their shift (0-based
        position within their chain).
    """
    offsets = [int(k, 16) for k in result]
    out: dict[str, int] = {}
    count = 0
    prev = None
    for off in offsets:
        if prev is not None and off == prev + 1:
            count += 1
        else:
            count = 0
        out[f"0x{off:X}"] = count
        prev = off
    return out


def filter_by_shift(result: dict[str, str], shift: int) -> dict[str, str]:
    """Keep only entries whose chain position equals ``shift``.

    Args:
        result: Ordered offset→value mapping from :func:`search_masks`.
        shift: The 0-based chain position to keep. ``0`` keeps every chain
            start (including lone entries).

    Returns:
        A new ordered mapping with only the matching entries.

    Raises:
        ValueError: If ``shift`` is negative.
    """
    if shift < 0:
        raise ValueError("shift must be >= 0")
    sh = shifts(result)
    return {k: v for k, v in result.items() if sh[k] == shift}


def decode_mask(raw: bytes) -> str:
    """Validate and decode a raw literal as an uppercase 32-hex mask.

    Args:
        raw: Raw bytes read from the metadata data region.

    Returns:
        The decoded ASCII mask string.

    Raises:
        ValueError: If ``raw`` is not an uppercase 32-hex mask.
    """
    if not is_upper_mask(raw):
        raise ValueError(
            f"offset does not hold an uppercase 32-hex mask "
            f"(got {len(raw)} bytes: {raw[:8]!r}...)"
        )
    return raw.decode("ascii")
