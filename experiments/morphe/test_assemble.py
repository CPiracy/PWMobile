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
