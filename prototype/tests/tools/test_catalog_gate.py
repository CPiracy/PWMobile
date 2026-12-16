"""Exercise the combined catalog acceptance gate on complete and partial routes."""

import json
import sys
from zipfile import ZipFile

import catalog_source_hints as catalog
import pytest


@pytest.mark.parametrize(("state", "expected"), [("reachable", 0), ("missing", 1), ("unreviewed", 1), ("excluded", 0)])
def test_full_catalog_exit_status_keeps_report(tmp_path, monkeypatch, state, expected):
    """Use a separate profile for the last item and retain evidence on failure."""
    import UnityPy

    apk = tmp_path / "local.zip"
    with ZipFile(apk, "w") as data:
        data.writestr(catalog.BUNDLE_PATH, b"")
    table = tmp_path / "CommonItem_JD.txt"
    table.write_text(
        "Id\tName\tDesc\tClassID\tSubClassID\tSourceId\n1\tA\t\t1\t0\t-1\n2\tB\t\t2\t0\t-1\n", encoding="utf-8"
    )
    monkeypatch.setattr(UnityPy, "load", lambda *_: None)
    monkeypatch.setattr(catalog, "read_table", lambda *_: ({},))
    monkeypatch.setattr(catalog, "cache_table", lambda *_: ({}, None, {"sha256": "fixture"}))
    output = tmp_path / "output.json"
    args = [
        "catalog",
        "--apk",
        str(apk),
        "--schema",
        str(table),
        "--tables",
        str(tmp_path),
        "--output",
        str(output),
        "--require-coverage",
    ]
    for i, status in enumerate(["reachable", state], 1):
        audit = tmp_path / f"{i}.json"
        audit.write_text(json.dumps([{"item_id": i, "status": status, "reason": "test"}]), encoding="utf-8")
        args.extend(["--audit-report", f"path{i}", str(audit)])
    reserve = tmp_path / "reserve.json"
    reserve.write_text(
        json.dumps([{"item_id": 2, "status": "reachable", "reason": "Pavilion", "source_type": "reserve"}]),
        encoding="utf-8",
    )
    args.extend(["--audit-report", "arbitrary-label", str(reserve)])
    monkeypatch.setattr(sys, "argv", args)
    assert catalog.main() == expected
    result = json.loads(output.read_bytes())
    assert result["items"][-1]["availability"]["status"] == state
    assert result["items"][-1]["reserve"][0]["reason"] == "Pavilion"
    assert result["summary"]["reserve_only"] == int(state in ("missing", "unreviewed"))

    args.append("--allow-reserve")
    output.unlink()
    assert catalog.main() == 0
    assert json.loads(output.read_bytes())["items"][-1]["availability"]["status"] == state
    output.unlink()
    reserve.write_text("[]", encoding="utf-8")
    assert catalog.main() == expected
