"""Check the documented acceptance index against a local client catalog."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "experiments" / "verify_quest_acceptance_index.py"


@pytest.mark.parametrize(
    ("id_sets", "code", "message"),
    [
        (["101-102", "104"], 0, "Covered 3 server IDs"),
        (["101-102", "102,104"], 2, "Duplicate server IDs in index: 102"),
        (["101-102", "103"], 2, "Missing server IDs: 104"),
        (["101-102", "103"], 2, "Unknown or client-only IDs: 103"),
        (["101-102", "104,104"], 2, "Duplicate server IDs in index: 104"),
        (["102-101", "104"], 2, "Invalid ID range: 102-101"),
    ],
)
def test_verified_index_checks_exact_server_ids(tmp_path, id_sets, code, message):
    """Match exact catalog IDs, rejecting overlap and client-only entries."""
    catalog = tmp_path / "evidence.json"
    catalog.write_text(
        json.dumps(
            {"101": {"client": False}, "102": {"client": False}, "103": {"client": True}, "104": {"client": False}}
        ),
        encoding="utf-8",
    )
    index = tmp_path / "index.json"
    index.write_text(
        json.dumps(
            {
                "version": 1,
                "groups": [
                    {"profile": "historical", "method": "tcp", "source": "early/quests.xml", "ids": id_sets[0]},
                    {
                        "profile": "linked-r5",
                        "method": "mounted_handler",
                        "source": "later/gather.log",
                        "ids": id_sets[1],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--index", str(index), "--catalog", str(catalog)],
        check=False,
        text=True,
        capture_output=True,
    )
    assert result.returncode == code
    assert message in result.stdout + result.stderr


def test_verified_index_reads_mounted_client_catalog(tmp_path):
    """Use the project's numerical catalog reader when the client tables are available."""
    table = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    table.parent.mkdir(parents=True)
    table.write_text("Id\tIsClientMis\tNextMisID0\n101\t0\t102\n102\t1\t-1\n", encoding="utf-8")
    index = tmp_path / "index.json"
    index.write_text(
        json.dumps(
            {
                "version": 1,
                "groups": [
                    {"profile": "historical", "method": "tcp", "source": "early/quests.xml", "ids": "101"},
                ],
            }
        ),
        encoding="utf-8",
    )
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--index", str(index), "--cdn-root", str(tmp_path)],
        check=False,
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0
    assert "Covered 1 server IDs" in result.stdout
