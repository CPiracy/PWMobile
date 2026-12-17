import itertools
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from struct import unpack_from

import pytest
import UnityPy
from layout import Layout


@pytest.mark.parametrize("normal,error", [(0, 1), (4, 5), (6, 7)])
def test_error_does_not_move_fields(normal, error):
    layout = Layout()
    pages = layout.templates()
    assert list(layout.rows(pages[normal])) == list(layout.rows(pages[error]))
    if normal != 4:
        assert (
            replace(layout, reserve_error_space=False).templates()[normal]
            != pages[error]
        )


def test_shared_status_and_symmetric_margins():
    layout = Layout()
    assert layout.templates()[3:6] == ("TFFT", "TFFL", "TFFL")
    assert layout.button_width == 200
    assert (
        layout.field_width
        == layout.digest_width
        == 2 * layout.button_width + layout.button_spacing
    )
    assert layout.server_toggle_x == layout.login_toggle_x == -125
    for width in (545, 605):
        ui = replace(layout, width=width)
        assert ui.width / 2 - ui.button_x - ui.button_width / 2 == 50
        assert ui.button_y - ui.button_height / 2 + ui.height / 2 == 24
        assert 2 * ui.button_x - ui.button_width == ui.button_spacing


@pytest.mark.parametrize("template", Layout().templates())
def test_centered_between_anchors(template):
    layout = Layout()
    rows = list(layout.rows(template))
    assert layout.title_y == 112 and layout.button_y == -102
    top = rows[0][1] + rows[0][2] / 2
    bottom = rows[-1][1] - rows[-1][2] / 2
    assert 98 - top == bottom + 78 >= 8
    for (_, y, h), (_, next_y, next_h) in itertools.pairwise(rows):
        assert y - h / 2 - (next_y + next_h / 2) == 8


def test_reject_overflow():
    with pytest.raises(ValueError, match="needs"):
        list(Layout(spacing=12).rows("TTFFL"))


@pytest.mark.skipif(
    "PWM_GLOBAL_APK" not in os.environ, reason="Global APK not supplied"
)
def test_action_typography(tmp_path):
    """Check all captions and both title anchors in the serialized Unity scene."""
    scene = tmp_path / "level0"
    subprocess.run(
        [
            sys.executable,
            Path(__file__).with_name("scene.py"),
            os.environ["PWM_GLOBAL_APK"],
            scene,
        ],
        check=True,
    )
    objects = next(iter(UnityPy.load(scene.read_bytes()).files.values())).objects
    for label, transform in [(1654, 1331), (1708, 1396), (2332, 2331)]:
        raw = objects[label].get_raw_data()
        length = unpack_from("<i", raw, 196)[0]
        assert (
            unpack_from("<i", raw, 200 + (length + 3) // 4 * 4)[0]
            == Layout().button_font_size
        )
        assert objects[transform].read().m_LocalScale.x == pytest.approx(
            Layout().button_text_scale
        )
    assert all(objects[i].get_raw_data()[12] for i in (1486, 1488))
    assert b"tongyong_btn_anniu01" in objects[2712].get_raw_data()
