"""Check the single-APK layout without requiring an Android SDK."""

import zipfile

import pytest
from assemble import assemble


def archive(path, files):
    """Write a small input with an uncompressed streaming asset."""
    with zipfile.ZipFile(path, "w") as output:
        for name in files:
            output.writestr(name, name.encode(), compress_type=zipfile.ZIP_STORED)


def test_one_apk(tmp_path):
    """Keep only the application and the patch assets before signing."""
    base, patch, apk = (tmp_path / name for name in ("base.apk", "patch.obb", "one.apk"))
    table = "assets/ResData/common/table.data"
    archive(base, ["AndroidManifest.xml", "assets/bin/Data/globalgamemanagers"])
    archive(patch, [table, "unity_obb_guid"])
    assemble(base, patch, apk)
    with zipfile.ZipFile(apk) as result:
        assert result.namelist() == ["AndroidManifest.xml", "assets/bin/Data/globalgamemanagers", table]
        assert result.read(table) == table.encode()
        assert result.getinfo(table).compress_type == zipfile.ZIP_STORED
    with pytest.raises(FileExistsError):
        assemble(base, patch, apk)
    assert apk.is_file()


@pytest.mark.parametrize("bad", ["assets/../bad", "assets/bin/file", "other", "assets//bad", "assets/..\\bad"])
def test_invalid_layout(tmp_path, bad):
    """Reject unsafe paths and collisions without creating a partial output."""
    base, patch, apk = (tmp_path / name for name in ("base.apk", "patch.obb", "one.apk"))
    archive(base, ["assets/bin/file"])
    archive(patch, ["assets/ResData/common/table.data", bad])
    with pytest.raises(ValueError):
        assemble(base, patch, apk)
    assert not apk.exists()


@pytest.mark.parametrize("origin", [b"https://patch.playperfectworld.com", b"unexpected"])
def test_lesson_layout(tmp_path, origin):
    """Move the film intact and fail closed for an unknown resource table."""
    base, patch, apk = (tmp_path / name for name in ("base.apk", "patch.obb", "one.apk"))
    with zipfile.ZipFile(base, "w") as app:
        app.writestr("resources.arsc", origin)
    archive(patch, ["assets/ResData/common/table.data", "assets/CG_FIRST.mp4"])
    (tmp_path / "classes.dex").write_bytes(b"lesson")
    (tmp_path / "ca.pem").write_bytes(b"test")
    if origin == b"unexpected":
        with pytest.raises(ValueError, match="CDN"):
            assemble(base, patch, apk, tmp_path)
        assert not apk.exists()
        return
    assemble(base, patch, apk, tmp_path)
    with zipfile.ZipFile(apk) as result:
        assert result.read("classes7.dex") == b"lesson"
        assert result.read("assets/pwm/ca.pem") == b"test"
        assert result.read("assets/pwm/CG_FIRST.mp4") == b"assets/CG_FIRST.mp4"
        assert "assets/CG_FIRST.mp4" not in result.namelist()
        assert result.read("resources.arsc") == b"http://127.0.0.1:19547/pwm-res-v01"
