"""Tests for APK repacking and the signing wrapper.

Repacking is tested on a synthetic APK (a small zip with a fake
global-metadata.dat and an unrelated entry) to prove the metadata entry is
swapped and everything else is preserved. Signing is tested for the binary
lookup: a clear FileNotFoundError names the missing tool, and the temp
keystore path is exercised only when the tools are present (skipped
otherwise so the suite runs on hosts without build-tools).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from locator import patch
from locator.il2cpp import METADATA_PATH


def make_fake_apk(path: Path, metadata: bytes) -> Path:
    """Write a minimal APK-like zip with a metadata entry and one other file."""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(METADATA_PATH, metadata)
        z.writestr("AndroidManifest.xml", b"<manifest/>")
        z.writestr("classes.dex", b"dex\n035\x00" + b"\x00" * 16)
    return path


META_OLD = b"old-metadata-bytes"
META_NEW = b"new-metadata-bytes"


def test_repack_swaps_metadata_preserves_others(tmp_path):
    src = make_fake_apk(tmp_path / "in.apk", META_OLD)
    out = tmp_path / "out.apk"
    patch.repack(src, out, META_NEW)
    with zipfile.ZipFile(out) as z:
        assert z.read(METADATA_PATH) == META_NEW
        assert z.read("AndroidManifest.xml") == b"<manifest/>"
        assert z.read("classes.dex").startswith(b"dex\n035")


def test_repack_source_missing_raises(tmp_path):
    with pytest.raises(FileNotFoundError, match="source APK not found"):
        patch.repack(tmp_path / "nope.apk", tmp_path / "out.apk", META_NEW)


def test_repack_no_metadata_entry_raises(tmp_path):
    src = tmp_path / "in.apk"
    with zipfile.ZipFile(src, "w") as z:
        z.writestr("AndroidManifest.xml", b"<manifest/>")
    with pytest.raises(FileNotFoundError, match="not present"):
        patch.repack(src, tmp_path / "out.apk", META_NEW)


def test_find_build_tool_missing_raises(monkeypatch):
    monkeypatch.delenv("ANDROID_HOME", raising=False)
    monkeypatch.delenv("ANDROID_SDK_ROOT", raising=False)
    monkeypatch.setenv("PATH", "/nonexistent")
    with pytest.raises(FileNotFoundError, match="apksigner"):
        patch._find_build_tool("apksigner")


def test_sign_with_user_keystore_missing_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("ANDROID_HOME", raising=False)
    monkeypatch.delenv("ANDROID_SDK_ROOT", raising=False)
    monkeypatch.setenv("PATH", "/nonexistent")
    apk = make_fake_apk(tmp_path / "in.apk", META_OLD)
    with pytest.raises(FileNotFoundError, match="apksigner"):
        patch.sign(apk, key=tmp_path / "no-ks.p12")


def test_strip_signature_removes_meta_inf(tmp_path):
    src = tmp_path / "in.apk"
    with zipfile.ZipFile(src, "w") as z:
        z.writestr("classes.dex", b"dex")
        z.writestr("META-INF/MANIFEST.MF", b"manifest")
        z.writestr("META-INF/CERT.RSA", b"sig")
    patch._strip_signature(src)
    with zipfile.ZipFile(src) as z:
        names = z.namelist()
    assert "classes.dex" in names
    assert not any(n.startswith("META-INF/") for n in names)


def _android_home() -> str | None:
    return os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")


REAL_APK = Path(
    "/data/pwmobile/work/mobile-sources/Global-AppGallery-C102114333.apk"
)


@pytest.mark.skipif(
    not (_android_home() and REAL_APK.exists()),
    reason="needs ANDROID_HOME and the reference APK",
)
def test_sign_with_temp_keystore_produces_verifiable_apk(tmp_path):
    """End-to-end: sign a copy of the real APK with a generated keystore.

    Uses the real APK (with a binary AndroidManifest) because apksigner infers
    the minimum SDK from it; a synthetic manifest would make apksigner fail.
    Skipped when ANDROID_HOME or the reference APK is absent.
    """
    apksigner = patch._find_build_tool("apksigner")
    work = tmp_path / "in.apk"
    shutil.copy2(REAL_APK, work)
    patch.sign(work)  # no key -> temp keystore
    proc = subprocess.run(
        [apksigner, "verify", str(work)],
        capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    # The metadata entry is intact after repack+sign.
    with zipfile.ZipFile(work) as z:
        assert z.read(METADATA_PATH)
