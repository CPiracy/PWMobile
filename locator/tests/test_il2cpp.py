"""Tests for the il2cpp metadata core, on synthetic bytes and a real APK.

The synthetic metadata is built to the real 24-byte header layout with a data
region holding the literal payloads. The core now scans the data region for
fixed-length hex runs (the string-literal heap is not addressed by a single
published table across il2cpp versions), so the tests assert on data-region
positions rather than a reconstructed table. A second set runs the same
functions against the real ``global-metadata.dat`` from a Global APK and
asserts the two known masks are found at their real file positions.
"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from locator import il2cpp, masks

MAGIC = 0xFAB11BAF
VERSION = 31


def build_metadata(literals: list[bytes], data_prefix: bytes = b"",
                   data_suffix: bytes = b"") -> bytes:
    """Build a minimal global-metadata.dat: header + tables (empty) + data.

    Args:
        literals: Byte payloads to place contiguously in the data region.
        data_prefix: Bytes to prepend in the data region (non-hex padding).
        data_suffix: Bytes to append in the data region.

    Returns:
        Bytes laid out as header, an empty tables region, then the data
        region (prefix + literals + suffix).
    """
    data = data_prefix + b"".join(literals) + data_suffix
    tables_offset = 24
    tables_size = 0
    data_offset = tables_offset + tables_size
    return (
        struct.pack("<IIIIII", MAGIC, VERSION, tables_offset, tables_size,
                    data_offset, len(data))
        + data
    )


def data_offset_of(meta: bytes) -> int:
    return il2cpp.Header.parse(meta).data_offset


MASK_A = b"989EDC24483C4C7B8601B2EA1C349B23"
MASK_B = b"C9EF44D1DF0376E22168B191D348598D"
DIGEST = b"abcdef0123456789abcdef0123456789"  # lowercase -> ignored by search


def test_header_parse_valid():
    meta = build_metadata([MASK_A])
    h = il2cpp.Header.parse(meta)
    assert h.magic == MAGIC
    assert h.version == VERSION
    assert h.data_size == 32


def test_header_parse_bad_magic():
    meta = bytearray(build_metadata([MASK_A]))
    meta[0:4] = b"\x00\x00\x00\x00"
    with pytest.raises(ValueError, match="magic"):
        il2cpp.Header.parse(bytes(meta))


def test_header_parse_too_short():
    with pytest.raises(ValueError, match="shorter"):
        il2cpp.Header.parse(b"\x00" * 10)


def test_iter_hex_windows_yields_data_region_positions():
    meta = build_metadata([MASK_A, MASK_B])
    doff = data_offset_of(meta)
    got = {off: payload for off, payload in il2cpp.iter_hex_windows(meta, 32)}
    # Both mask starts are yielded; the run of 64 hex bytes yields a window at
    # every start position 0..32, so the dict has 33 entries. We only assert
    # the two canonical mask positions are present with the right payloads.
    assert got[doff] == MASK_A
    assert got[doff + 32] == MASK_B


def test_iter_hex_windows_embedded_in_longer_run():
    # A mask embedded in a longer hex run: the window at the mask start must
    # be yielded even though the run is 48 bytes.
    prefix = b"a518e3a17c1c"  # 12 lowercase hex
    tail = b"9999"
    meta = build_metadata([prefix + MASK_A + tail])
    doff = data_offset_of(meta)
    got = {off: payload for off, payload in il2cpp.iter_hex_windows(meta, 32)}
    # The mask window starts at doff + 12.
    assert got[doff + 12] == MASK_A


def test_iter_hex_windows_ignores_non_hex_padding():
    meta = build_metadata([MASK_A], data_prefix=b"\x00\x01\x02not-hex",
                          data_suffix=b"\xff\xfe")
    doff = data_offset_of(meta)
    got = list(il2cpp.iter_hex_windows(meta, 32))
    # The non-hex prefix breaks the window; only the mask window (and any
    # all-hex windows inside the suffix, of which there are none) is yielded.
    assert (doff + len(b"\x00\x01\x02not-hex"), MASK_A) in got


def test_read_at_returns_literal():
    meta = build_metadata([MASK_A])
    assert il2cpp.read_at(meta, data_offset_of(meta))[:32] == MASK_A


def test_read_at_outside_data_raises():
    meta = build_metadata([MASK_A])
    with pytest.raises(ValueError, match="outside the data region"):
        il2cpp.read_at(meta, 0)


def test_write_at_replaces_in_place_and_preserves_length():
    meta = build_metadata([MASK_A, MASK_B])
    doff = data_offset_of(meta)
    target = doff + 32
    new = b"00000000000000000000000000000000"
    out = il2cpp.write_at(meta, target, new)
    assert len(out) == len(meta)
    assert il2cpp.read_at(out, target)[:32] == new
    assert il2cpp.read_at(out, doff)[:32] == MASK_A


def test_write_at_out_of_range_raises():
    meta = build_metadata([MASK_A])
    with pytest.raises(ValueError, match="outside the data region"):
        il2cpp.write_at(meta, 0, b"X" * 32)


def test_find_value_finds_both_occurrences():
    meta = build_metadata([MASK_A, MASK_A])
    doff = data_offset_of(meta)
    assert il2cpp.find_value(meta, MASK_A) == [doff, doff + 32]


def test_find_value_absent_returns_empty():
    meta = build_metadata([MASK_A])
    assert il2cpp.find_value(meta, MASK_B) == []


def test_search_masks_upper_only():
    meta = build_metadata([MASK_A, DIGEST])
    doff = data_offset_of(meta)
    found = masks.search_masks(meta)
    assert found == {f"0x{doff:X}": MASK_A.decode()}


def test_is_mask_rejects_wrong_length():
    assert masks.is_mask(MASK_A)
    assert not masks.is_mask(MASK_A[:31])
    assert not masks.is_mask(b"\xff" * 32)


def test_decode_mask_rejects_lowercase():
    with pytest.raises(ValueError, match="uppercase"):
        masks.decode_mask(DIGEST)
    assert masks.decode_mask(MASK_A) == MASK_A.decode()


def test_shifts_assigns_position_in_chain():
    # Offsets 0x10,0x11,0x12 form a chain (shifts 0,1,2); 0x20 is a lone
    # chain (shift 0); 0x30,0x31 another chain (0,1).
    result = {
        "0x10": "A", "0x11": "B", "0x12": "C",
        "0x20": "D",
        "0x30": "E", "0x31": "F",
    }
    assert masks.shifts(result) == {
        "0x10": 0, "0x11": 1, "0x12": 2,
        "0x20": 0,
        "0x30": 0, "0x31": 1,
    }


def test_filter_by_shift_zero_keeps_starts_and_lones():
    result = {
        "0x10": "A", "0x11": "B", "0x12": "C",
        "0x20": "D",
        "0x30": "E", "0x31": "F",
    }
    kept = masks.filter_by_shift(result, 0)
    assert kept == {"0x10": "A", "0x20": "D", "0x30": "E"}


def test_filter_by_shift_one_keeps_second_positions():
    result = {
        "0x10": "A", "0x11": "B", "0x12": "C",
        "0x20": "D",
        "0x30": "E", "0x31": "F",
    }
    kept = masks.filter_by_shift(result, 1)
    assert kept == {"0x11": "B", "0x31": "F"}


def test_filter_by_shift_negative_raises():
    with pytest.raises(ValueError, match="shift must be >= 0"):
        masks.filter_by_shift({"0x10": "A"}, -1)


# --- Real APK regression -------------------------------------------------

REAL_APK = Path(
    "/data/pwmobile/work/mobile-sources/Global-AppGallery-C102114333.apk"
)
EXPECTED = {
    "989EDC24483C4C7B8601B2EA1C349B23",
    "C9EF44D1DF0376E22168B191D348598D",
}
# Real file positions confirmed by direct scan of the metadata data region.
REAL_OFFSETS = {
    "989EDC24483C4C7B8601B2EA1C349B23": 0x446B8,
    "C9EF44D1DF0376E22168B191D348598D": 0x4BEB8,
}


@pytest.mark.skipif(not REAL_APK.exists(), reason="real APK not present")
def test_search_masks_real_apk_finds_known_masks():
    meta = il2cpp.read_metadata(REAL_APK)
    found = masks.search_masks(meta)
    # The data region holds other 32-hex windows (table data and shifts);
    # search reports distinct uppercase candidates. The two known masks must
    # be among them at their real file offsets.
    assert EXPECTED.issubset(found.values()), f"missing {EXPECTED - set(found.values())}"
    for value, off in REAL_OFFSETS.items():
        assert found.get(f"0x{off:X}") == value, (
            f"mask {value} not at 0x{off:X}; found offsets for it: "
            f"{[k for k, v in found.items() if v == value]}"
        )


@pytest.mark.skipif(not REAL_APK.exists(), reason="real APK not present")
def test_read_at_real_apk_known_offsets():
    meta = il2cpp.read_metadata(REAL_APK)
    for value, off in REAL_OFFSETS.items():
        assert masks.decode_mask(il2cpp.read_at(meta, off)[:32]) == value
