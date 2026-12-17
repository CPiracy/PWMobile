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

    for sprite in (1545, 1620):
        assert unpack_from("<i", updated[sprite].get_raw_data(), 136)[0] == 90
    for line, anchor in ((1035, 1486), (1096, 1488)):
        assert updated[line].read().m_IsActive
        assert unpack_from("<i", updated[anchor].get_raw_data(), 60)[0] == 0
        assert unpack_from("<iq", updated[anchor].get_raw_data(), 44) == (0, 1168)
    for component, owner, script in ((2114, 2110, 6772), (2124, 2120, 2703)):
        raw = updated[component].get_raw_data()
        assert unpack_from("<iqiiq", raw) == (0, owner, 1, 1, script)
        assert any(ref.component.m_PathID == component for ref in updated[owner].read().m_Component)
    assert unpack_from("<iq", updated[2114].get_raw_data(), 32) == (0, 2112)
    assert unpack_from("<iq", updated[2124].get_raw_data(), 36) == (0, 2132)
    for identifier in (2172, 2192):
        background = updated[identifier].get_raw_data()
        assert b"Chat_bg_input_xinxi" in background
        assert unpack_from("<i", background, 168)[0] == 1
    assert b"common_x_toggle_01" in updated[2132].get_raw_data()
    assert b"common_x_toggle_02" in updated[2142].get_raw_data()
    events = updated[1548].get_raw_data()
    assert events.index(b"Submit") < events.index(b"SaveState") < events.index(b"OnClick")
    assert b"LessonEndpoint" in updated[2114].get_raw_data()
    assert b"LessonSaveServer" in updated[2125].get_raw_data()
    for gate, visible in ((2152, 1), (2162, 0)):
        assert unpack_from("<iqi", updated[gate].get_raw_data(), 32) == (0, 2100, visible)
