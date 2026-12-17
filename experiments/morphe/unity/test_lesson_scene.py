"""Check the local scene conversion against the developer's own Global 252 input."""

import os
from pathlib import Path
from struct import unpack_from
from zipfile import ZipFile

import pytest
import UnityPy
from lesson_scene import build


def test_reject_other_scene():
    """Never try to interpret offsets in a different Unity build."""
    with pytest.raises(ValueError, match="Global 252"):
        build(b"other scene")


@pytest.mark.skipif("PWM_GLOBAL_APK" not in os.environ, reason="Private Global APK not supplied")
def test_startup_order():
    """Check that the original download panel survives alongside the local dialog."""
    with ZipFile(Path(os.environ["PWM_GLOBAL_APK"])) as apk:
        source = apk.read("assets/bin/Data/level0")
    original = next(iter(UnityPy.load(source).files.values())).objects
    updated = next(iter(UnityPy.load(build(source)).files.values())).objects
    assert {i for i in original if updated[i].get_raw_data() != original[i].get_raw_data()} == {131, 141, 282}
    assert not updated[80].read().m_IsActive
    assert updated[1080].read().m_IsActive
    assert updated[1052].read().m_Name == "LessonGate"
    for gate, target, enabled in ((1549, 131, 1), (2005, 141, 1), (1546, 1080, 0)):
        assert unpack_from("<iqi", updated[gate].get_raw_data(), 32) == (0, target, enabled)
        assert updated[target].read().m_IsActive != enabled
    assert b"OnDoDownload" in updated[548].get_raw_data()
    assert b"OnDoDownload" not in updated[1548].get_raw_data()
    assert b"pwmlocal252://connect" in updated[1654].get_raw_data()
