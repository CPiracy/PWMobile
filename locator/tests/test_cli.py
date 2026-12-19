"""CLI tests for search / verify / modify via Typer's CliRunner.

The CLI uses a callback with a required ``apk`` positional followed by a
subcommand (``locator game.apk search``), mirroring the ``iso_editor`` shape.
These tests exercise the argument contract and output shapes without the
Android build-tools; ``modify``'s signing is monkeypatched so only the repack
path and argument handling are checked.
"""

from __future__ import annotations

import json
import struct
import zipfile
from pathlib import Path

from typer.testing import CliRunner

from locator import il2cpp, patch
from locator.cli import app
from locator.il2cpp import METADATA_PATH

runner = CliRunner()

MAGIC = 0xFAB11BAF
MASK_A = b"989EDC24483C4C7B8601B2EA1C349B23"
MASK_B = b"C9EF44D1DF0376E22168B191D348598D"


def build_metadata(literals: list[bytes], data_prefix: bytes = b"",
                   data_suffix: bytes = b"") -> bytes:
    """Minimal metadata: header + empty tables + data region.

    Args:
        literals: Byte payloads placed contiguously in the data region.
        data_prefix: Bytes prepended in the data region.
        data_suffix: Bytes appended in the data region.
    """
    data = data_prefix + b"".join(literals) + data_suffix
    tables_offset, tables_size = 24, 0
    data_offset = tables_offset + tables_size
    return (struct.pack("<IIIIII", MAGIC, 31, tables_offset, tables_size,
                        data_offset, len(data)) + data)


def make_fake_apk(path: Path, metadata: bytes) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(METADATA_PATH, metadata)
        z.writestr("classes.dex", b"dex")
    return path


def data_offset_of(meta: bytes) -> int:
    return il2cpp.Header.parse(meta).data_offset


def test_search_prints_json_of_upper_masks(tmp_path):
    meta = build_metadata([MASK_A, MASK_B])
    apk = make_fake_apk(tmp_path / "g.apk", meta)
    res = runner.invoke(app, [str(apk), "search"])
    assert res.exit_code == 0, res.output
    found = json.loads(res.output)
    # Sliding windows over the 64-hex block yield several distinct values;
    # the two canonical masks must be among them, at their start offsets.
    doff = data_offset_of(meta)
    assert found[f"0x{doff:X}"] == MASK_A.decode()
    assert found[f"0x{doff + 32:X}"] == MASK_B.decode()
    assert all(k.startswith("0x") for k in found)


def test_search_shift_zero_keeps_chain_starts_and_lones(tmp_path):
    # Two back-to-back 32-hex masks form one 64-hex run; the sliding windows
    # produce a chain of consecutive offsets. --shift 0 keeps only the first
    # window of each chain (and any lone entry).
    meta = build_metadata([MASK_A, MASK_B])
    apk = make_fake_apk(tmp_path / "g.apk", meta)
    doff = data_offset_of(meta)
    res = runner.invoke(app, [str(apk), "search", "--shift", "0"])
    assert res.exit_code == 0, res.output
    found = json.loads(res.output)
    # The chain starts at doff; only that entry has shift 0.
    assert list(found) == [f"0x{doff:X}"]
    assert found[f"0x{doff:X}"] == MASK_A.decode()


def test_search_shift_selects_position_within_chain(tmp_path):
    # A lone 32-hex literal is a chain of one (shift 0). A second literal far
    # away is another lone chain (shift 0). There is no shift-1 entry.
    meta = build_metadata([MASK_A], data_suffix=b"\x00" * 64 + MASK_B)
    apk = make_fake_apk(tmp_path / "g.apk", meta)
    doff = data_offset_of(meta)
    res = runner.invoke(app, [str(apk), "search", "--shift", "0"])
    assert res.exit_code == 0, res.output
    found = json.loads(res.output)
    # Both literals are lone chains -> both at shift 0.
    assert f"0x{doff:X}" in found
    res1 = runner.invoke(app, [str(apk), "search", "--shift", "1"])
    assert res1.exit_code == 0
    assert json.loads(res1.output) == {}
    res = runner.invoke(app, [str(tmp_path / "nope.apk"), "search"])
    assert res.exit_code != 0
    assert "not found" in res.output


def test_verify_prints_raw_value(tmp_path):
    meta = build_metadata([MASK_A, MASK_B])
    apk = make_fake_apk(tmp_path / "g.apk", meta)
    off = data_offset_of(meta)
    res = runner.invoke(app, [str(apk), "verify", f"0x{off:X}"])
    assert res.exit_code == 0, res.output
    assert res.output.strip() == MASK_A.decode()


def test_verify_bad_offset_literal_errors(tmp_path):
    meta = build_metadata([MASK_A])
    apk = make_fake_apk(tmp_path / "g.apk", meta)
    res = runner.invoke(app, [str(apk), "verify", "0xZZZ"])
    assert res.exit_code != 0


def test_modify_requires_offset_or_old(tmp_path):
    apk = make_fake_apk(tmp_path / "g.apk", build_metadata([MASK_A]))
    res = runner.invoke(app, [str(apk), "modify", str(tmp_path / "o.apk"),
                              "--new", "A" * 32])
    assert res.exit_code == 2
    assert "--offset or --old" in res.output


def test_modify_new_must_be_32_chars(tmp_path):
    apk = make_fake_apk(tmp_path / "g.apk", build_metadata([MASK_A]))
    res = runner.invoke(app, [str(apk), "modify", str(tmp_path / "o.apk"),
                              "--offset", "0x10", "--new", "short"])
    assert res.exit_code == 2
    assert "32 chars" in res.output


def test_modify_by_offset_repacks_and_signs(tmp_path, monkeypatch):
    meta = build_metadata([MASK_A, MASK_B])
    apk = make_fake_apk(tmp_path / "g.apk", meta)
    out = tmp_path / "o.apk"
    signed: list = []
    monkeypatch.setattr(patch, "sign", lambda apk, key=None, password=None: signed.append(str(apk)))
    off = data_offset_of(meta) + 32
    new = "0" * 32
    res = runner.invoke(app, [str(apk), "modify", str(out),
                              "--offset", f"0x{off:X}", "--new", new])
    assert res.exit_code == 0, res.output
    assert signed == [str(out)]
    with zipfile.ZipFile(out) as z:
        new_meta = z.read(METADATA_PATH)
    assert il2cpp.read_at(new_meta, off)[:32] == new.encode()
    assert il2cpp.read_at(new_meta, data_offset_of(meta))[:32] == MASK_A


def test_modify_by_offset_with_old_mismatch_fails(tmp_path, monkeypatch):
    meta = build_metadata([MASK_A, MASK_B])
    apk = make_fake_apk(tmp_path / "g.apk", meta)
    monkeypatch.setattr(patch, "sign", lambda *a, **k: None)
    off = data_offset_of(meta) + 32
    res = runner.invoke(app, [str(apk), "modify", str(tmp_path / "o.apk"),
                              "--offset", f"0x{off:X}",
                              "--old", MASK_A.decode(),
                              "--new", "0" * 32])
    assert res.exit_code == 1
    assert "expected" in res.output


def test_modify_by_value_replaces_unique_match(tmp_path, monkeypatch):
    meta = build_metadata([MASK_A, MASK_B])
    apk = make_fake_apk(tmp_path / "g.apk", meta)
    monkeypatch.setattr(patch, "sign", lambda *a, **k: None)
    new = "F" * 32
    res = runner.invoke(app, [str(apk), "modify", str(tmp_path / "o.apk"),
                              "--old", MASK_A.decode(), "--new", new])
    assert res.exit_code == 0, res.output
    with zipfile.ZipFile(tmp_path / "o.apk") as z:
        new_meta = z.read(METADATA_PATH)
    assert il2cpp.find_value(new_meta, new.encode())
    assert not il2cpp.find_value(new_meta, MASK_A)


def test_modify_by_value_nonunique_fails(tmp_path, monkeypatch):
    meta = build_metadata([MASK_A, MASK_A])
    apk = make_fake_apk(tmp_path / "g.apk", meta)
    monkeypatch.setattr(patch, "sign", lambda *a, **k: None)
    res = runner.invoke(app, [str(apk), "modify", str(tmp_path / "o.apk"),
                              "--old", MASK_A.decode(), "--new", "0" * 32])
    assert res.exit_code == 1
    assert "expected exactly 1" in res.output
