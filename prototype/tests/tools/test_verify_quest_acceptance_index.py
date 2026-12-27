"""Check the documented acceptance index against a local client catalog."""

import hashlib
import io
import json
import subprocess
import sys
import tarfile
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
    """Match exact catalog IDs, rejecting overlap and client-only entries.

    Args:
        tmp_path: Disposable directory for the numerical catalog and index.
        id_sets: ID expressions provided in the two receipt groups.
        code: Expected CLI exit status.
        message: Expected coverage confirmation or error diagnostic.
    """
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
    """Use the project's numerical catalog reader when the client tables are available.

    Args:
        tmp_path: Disposable directory for the client tables and index.
    """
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


def receipt_group(source, content, quest_id=101):
    """Describe an acceptance fixture using its actual raw bytes.

    Args:
        source: Relative path to the artifact in the fixture archive.
        content: Bytes originally recorded by the acceptance fixture.
        quest_id: Server quest represented by the fixture.

    Returns:
        An indexed receipt group with its original size and digest.
    """
    return {
        "profile": "historical",
        "method": "tcp",
        "source": source,
        "ids": str(quest_id),
        "size": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
    }


def run_archive_check(root, groups, *sources, with_catalog=True):
    """Invoke the verifier for an archive fixture and its exact ID set.

    Args:
        root: Archive fixture directory under pytest's temporary path.
        groups: Receipt groups with expected sizes and digests.
        *sources: Optional indexed sources to verify instead of the full archive.
        with_catalog: Whether to verify membership against the fixture client catalog.

    Returns:
        The verifier subprocess result with captured output.

    Raises:
        OSError: A fixture cannot be written or the subprocess cannot start.
    """
    catalog = root.parent / "evidence.json"
    catalog.write_text(json.dumps({row["ids"]: {"client": False} for row in groups}), encoding="utf-8")
    index = root.parent / "index.json"
    index.write_text(json.dumps({"version": 1, "groups": groups}), encoding="utf-8")
    command = [sys.executable, str(SCRIPT), "--index", str(index), "--archive-root", str(root)]
    if with_catalog:
        command.extend(("--catalog", str(catalog)))
    for source in sources:
        command.extend(("--archive-source", source))
    return subprocess.run(command, check=False, text=True, capture_output=True)


@pytest.mark.parametrize(
    ("payload", "status", "reason"),
    [
        (b"quest paid", 0, "Verified 1 archive sources"),
        (None, 2, "Archive source is missing: paid.log"),
        (b"quest void", 2, "Archive source SHA-256 mismatch: paid.log"),
        (b"another size", 2, "Archive source size mismatch: paid.log"),
    ],
)
def test_archive_integrity_checks_regular_files(tmp_path, payload, status, reason):
    """Check exact content, matched size and a missing source.

    Args:
        tmp_path: Disposable directory for a source archive.
        payload: Bytes currently in the archive, or None for a missing file.
        status: Expected verifier exit status.
        reason: Expected diagnostic or confirmation.
    """
    archive = tmp_path / "archive"
    archive.mkdir()
    if payload is not None:
        (archive / "paid.log").write_bytes(payload)
    result = run_archive_check(archive, [receipt_group("paid.log", b"quest paid")])
    assert result.returncode == status
    assert reason in result.stdout + result.stderr


def test_archive_integrity_allows_an_indexed_subset(tmp_path):
    """Verify one distributed file while another indexed file is unavailable.

    Args:
        tmp_path: Disposable directory containing only the selected source.
    """
    archive = tmp_path / "archive"
    archive.mkdir()
    paid = b"quest paid"
    (archive / "paid.log").write_bytes(paid)
    groups = [receipt_group("paid.log", paid), receipt_group("absent.log", b"missing", quest_id=102)]
    result = run_archive_check(archive, groups, "paid.log")
    assert result.returncode == 0
    assert "Verified 1 archive sources" in result.stdout


def test_archive_integrity_rejects_an_outside_symlink(tmp_path):
    """Reject an indexed path whose physical target is outside the root.

    Args:
        tmp_path: Disposable parent of the archive and its sibling log.
    """
    archive = tmp_path / "archive"
    archive.mkdir()
    outside = tmp_path / "outside.log"
    outside.write_bytes(b"quest paid")
    try:
        (archive / "paid.log").symlink_to(outside)
    except OSError as error:
        pytest.skip(f"Platform cannot create the archive fixture symlink: {error}")
    result = run_archive_check(archive, [receipt_group("paid.log", b"quest paid")])
    assert result.returncode == 2
    assert "Archive source escapes root: paid.log" in result.stderr


def test_archive_integrity_rejects_parent_paths(tmp_path):
    """Reject a lexical parent component even when the sibling exists.

    Args:
        tmp_path: Disposable parent of the archive and its sibling log.
    """
    archive = tmp_path / "archive"
    archive.mkdir()
    (tmp_path / "outside.log").write_bytes(b"quest paid")
    result = run_archive_check(archive, [receipt_group("../outside.log", b"quest paid")])
    assert result.returncode == 2
    assert "Index sources must use archive-relative paths" in result.stderr


@pytest.mark.parametrize(
    ("indexed_content", "code", "reason"),
    [
        (b"<testcase/>", 0, "Verified 1 archive sources"),
        (b"<testfail/>", 2, "Archive source SHA-256 mismatch: proof.tar.gz!results/tcp.xml"),
    ],
)
def test_archive_integrity_reads_indexed_member(tmp_path, indexed_content, code, reason):
    """Confirm that a sealed tar.gz still requires the correct member digest.

    Args:
        tmp_path: Disposable directory for a synthetic tar.gz artifact.
        indexed_content: The raw bytes whose digest is stored for the member.
        code: Expected CLI exit status.
        reason: Expected confirmation or corruption diagnostic.
    """
    root = tmp_path / "archive"
    root.mkdir()
    expected = b"<testcase/>"
    bundle = root / "proof.tar.gz"
    with tarfile.open(bundle, "w:gz") as archive:
        member = tarfile.TarInfo("results/tcp.xml")
        member.size = len(expected)
        archive.addfile(member, io.BytesIO(expected))
    group = receipt_group("proof.tar.gz!results/tcp.xml", indexed_content)
    group["container"] = {"size": bundle.stat().st_size, "sha256": hashlib.sha256(bundle.read_bytes()).hexdigest()}
    result = run_archive_check(root, [group])
    assert result.returncode == code
    assert reason in result.stdout + result.stderr


def test_archive_integrity_can_run_without_client_tables(tmp_path):
    """Check a local artifact even when the client catalog lives elsewhere.

    Args:
        tmp_path: Disposable directory for a source and its integrity index.
    """
    archive = tmp_path / "archive"
    archive.mkdir()
    content = b"quest paid"
    (archive / "paid.log").write_bytes(content)
    result = run_archive_check(archive, [receipt_group("paid.log", content)], with_catalog=False)
    assert result.returncode == 0
    assert "Verified 1 archive sources" in result.stdout
    assert "Covered" not in result.stdout


def test_archive_integrity_rejects_an_unindexed_choice(tmp_path):
    """Require each selected source to be an exact index reference.

    Args:
        tmp_path: Disposable directory containing the requested archive.
    """
    archive = tmp_path / "archive"
    archive.mkdir()
    result = run_archive_check(archive, [receipt_group("paid.log", b"quest paid")], "unknown.log")
    assert result.returncode == 2
    assert "Archive source is not indexed: unknown.log" in result.stderr
