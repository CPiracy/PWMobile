"""Generate the centered Global 252 scene for the offline and loopback exercises."""

import sys
from copy import copy
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack_from
from zipfile import ZipFile

import UnityPy
from layout import Layout
from lesson_scene import (
    LEVEL_SHA256,
    bind_gate,
    bind_labels,
    bind_server,
    copy_panel,
    string,
)

src = Path(sys.argv[1])
with ZipFile(src) as z:
    data = z.read("assets/bin/Data/level0")
if sha256(data).hexdigest() != LEVEL_SHA256:
    raise ValueError("Expected Global 252 level0")
scene = next(iter(UnityPy.load(data).files.values()))
o = scene.objects
copy_panel(o)
bind_gate(scene)
bind_labels(scene)
bind_server(scene)


def put(i, offset, fmt, *args):
    v = o[i]
    r = v.data or v.get_raw_data()
    b = pack("<" + fmt, *args)
    v.set_raw_data(r[:offset] + b + r[offset + len(b) :])


def move(i, x, y):
    put(i, 28, "ff", x, y)


def active(i, on):
    item = o[i]
    item.set_raw_data((item.data or item.get_raw_data())[:-1] + bytes([on]))


for i, on in [
    (131, 0),
    (141, 0),
    (1080, 1),
    (1081, 0),
    (1037, 0),
    (2100, 0),
    (1075, 0),
]:
    active(i, on)


def clone(i, ref, raw):
    if i in o:
        raise ValueError(f"Duplicate scene object {i}")
    v = copy(o[ref])
    v.path_id = i
    v.set_raw_data(raw)
    o[i] = v


def attach(p, i):
    raw = o[p].data
    num = unpack_from("<i", raw, 52)[0]
    o[p].set_raw_data(
        raw[:52] + pack("<i", num + 1) + raw[56:-12] + pack("<iq", 0, i) + raw[-12:]
    )


def node(i, title, x, y, components, parent=1288):
    refs = b"".join(pack("<iq", 0, c) for c in [i + 1] + components)
    clone(
        i,
        75,
        pack("<i", 1 + len(components))
        + refs
        + pack("<i", 5)
        + string("Lesson" + title)
        + bytes([0, 0, 1]),
    )
    clone(
        i + 1, 285, pack("<iq10fiiq", 0, i, 0, 0, 0, 1, x, y, 0, 1, 1, 1, 0, 0, parent)
    )
    attach(parent, i + 1)


def sprite(i, title, x, y, atlas, s, w, h, depth, sliced=0, parent=1288):
    node(i, title, x, y, [i + 2], parent)
    r = o[2172].data
    clone(
        i + 2,
        2172,
        pack("<iq", 0, i)
        + r[12:136]
        + pack("<iii", w, h, depth)
        + r[148:168]
        + pack("<i", sliced)
        + r[172:212]
        + pack("<q", atlas)
        + string(s)
        + r[-8:],
    )


def label(i, title, x, y, w, h, txt, *, interactive=True, parent=1288):
    node(i, title, x, y, [i + 2, i + 3, i + 4] if interactive else [i + 2], parent)
    r = o[2112].data
    clone(
        i + 2,
        2112,
        pack("<iq", 0, i)
        + r[12:136]
        + pack("<iii", w, h, 520)
        + r[148:196]
        + string(txt)
        + r[196 + len(string("Server address")) :],
    )
    if not interactive:
        return
    clone(
        i + 3,
        2113,
        pack("<iq", 0, i) + o[2113].data[12:44] + pack("<6f", w, h, 0, 0, 0, 0),
    )
    clone(i + 4, 2003, pack("<iq", 0, i) + o[2003].data[12:])


def switch(target):
    for on in (0, 1):
        i = 4000 + target * 10 + on * 4
        node(i, ("On" if on else "Off") + str(target), 0, 0, [i + 2])
        clone(i + 2, 1549, pack("<iqiiqiiqi", 0, i, 1, 1, 1808, 0, 0, target, on))
    active(target, False)


ui = Layout()
move(1288, 0, 0)
move(1310, 0, 0)
put(1626, 136, "ii", ui.width, ui.height)
move(1378, 0, ui.title_y)
move(1322, 0, ui.button_y)
active(1193, False)
move(1247, -ui.button_x, 0)
for i in [1581, 1717]:
    put(i, 136, "ii", ui.button_width, ui.button_height)
for i in [1442, 1443]:
    put(i, 44, "ff", ui.button_width, ui.button_height)
for i in [1654, 1708]:
    put(i, 136, "i", round((ui.button_width - 12) / ui.button_text_scale))
for i in [1545, 1620]:
    put(i, 136, "i", 78)
for j, text in [
    (1691, "Выбор сервера"),
    (1654, "[url=pwmlocal252://connect]Подключиться[/url]"),
]:
    raw = o[j].data
    length = unpack_from("<i", raw, 196)[0]
    o[j].set_raw_data(raw[:196] + string(text) + raw[200 + ((length + 3) // 4) * 4 :])
sprite(
    2320,
    "Gold",
    0,
    ui.button_y,
    74,
    "tongyong_btn_anniu02",
    ui.button_width,
    ui.button_height,
    12,
    1,
)
label(
    2330,
    "Single",
    0,
    ui.button_y,
    round((ui.button_width - 12) / ui.button_text_scale),
    round(ui.button_height / ui.button_text_scale),
    "",
)
sprite(
    2340,
    "Cross",
    ui.width / 2 - 39.5,
    ui.title_y,
    74,
    "common_x_button_close_01",
    52,
    52,
    15,
)
label(
    2350,
    "Close",
    ui.width / 2 - 39.5,
    ui.title_y,
    52,
    50,
    "[url=pwmlocal252://close]×[/url]",
)
for i in [1331, 1396, 2331]:
    put(i, 40, "ff", ui.button_text_scale, ui.button_text_scale)

sprite(
    2700,
    "Action",
    ui.button_x,
    ui.button_y,
    74,
    "tongyong_btn_anniu02",
    ui.button_width,
    ui.button_height,
    16,
    1,
)
sprite(
    2710,
    "AccountAction",
    ui.button_x,
    ui.button_y,
    74,
    "tongyong_btn_anniu01",
    ui.button_width,
    ui.button_height,
    16,
    1,
)
switch(2710)
for i, x in [(2720, 0), (2730, ui.button_x)]:
    sprite(
        i,
        "Disabled" + str(i),
        x,
        ui.button_y,
        74,
        "tongyong_btn_anniu01",
        ui.button_width,
        ui.button_height,
        18,
        1,
    )
    put(i + 2, 116, "3f", 0.79, 0.79, 0.79)
    switch(i)
active(2720, True)
move(1246, ui.button_x, 0)
for i in [1036, 1037, 2320, 2330, 2340, 2350, 2700]:
    switch(i)
for i in [2320, 2330]:
    active(i, 1)
raw = o[2332].data
o[2332].set_raw_data(raw[:196] + string("[756F79]Подключиться[-]") + raw[200:])


def frame(i, parent, y, w, h):
    for k in range(2):
        sprite(
            i + k * 10,
            "Panel" + str(i + k * 10),
            0,
            y,
            75,
            "Chat_bg_input_xinxi",
            w - 4 * k,
            h - 4 * k,
            30 + k,
            1,
            parent,
        )
    put(i + 2, 116, "3f", 0.54, 0.46, 0.61)


for page, layout in enumerate(ui.templates()):
    group = 3000 + page * 2
    node(group, "Group" + str(page), 0, 0, [])
    switch(group)
    active(group, page == 0)
    parent = group + 1
    blank = {0: 0, 6: 2}.get(page) if ui.reserve_error_space else None
    j = 0
    for slot, (kind, y, height) in enumerate(ui.rows(layout)):
        if slot == blank:
            continue
        i = 5000 + page * 400 + j * 70
        if kind == "H":
            frame(i, parent, y, ui.digest_width, ui.digest_height)
            for k in range(4):
                label(
                    i + 20 + 10 * k,
                    f"Hex{k}",
                    0,
                    y + (1.5 - k) * ui.digest_step,
                    ui.digest_width - 14,
                    ui.digest_step,
                    "",
                    interactive=False,
                    parent=parent,
                )
            continue
        if kind == "F":
            frame(i, parent, y, ui.field_width, height)
        x = 0
        if kind in "SL":
            left = ui.server_toggle_x if kind == "S" else ui.login_toggle_x
            x = (ui.toggle_size + ui.toggle_gap) / 2
            sprite(
                i,
                "Box" + str(page),
                left,
                y,
                74,
                "common_x_toggle_02",
                height,
                height,
                40,
                parent=parent,
            )
            sprite(
                i + 10,
                "Tick" + str(page),
                left,
                y,
                74,
                "common_x_toggle_01",
                round(height * 28 / 32),
                round(height * 21 / 32),
                42,
                parent=parent,
            )
            switch(i + 10)
        value = ""
        if page == 0:
            value = [
                "",
                "[url=pwmlocal252://remember]Запомнить сервер[/url]",
            ][j]
        label(
            i + 20,
            f"G{page}R{j}",
            x,
            y,
            ui.width - 65 if x else ui.width - 19,
            height,
            value,
            interactive=kind != "T",
            parent=parent,
        )
        j += 1
for i in [1654, 1708, 2332]:
    length = unpack_from("<i", o[i].data, 196)[0]
    put(i, 200 + ((length + 3) // 4) * 4, "i", ui.button_font_size)
geometry = Path(sys.argv[2]).with_name("InputGeometry.java")
rows = [
    "{" + ",".join(f"{y}f" for kind, y, _ in ui.rows(page) if kind == "F") + "}"
    for page in ui.templates()
]
geometry.write_text(
    "package lab.pwm.dialog; final class InputGeometry {"
    f"static final int WIDTH={ui.field_width - 12}, HEIGHT={ui.field_height - 4};"
    "static final float[][] Y={" + ",".join(rows) + "};}\n",
    encoding="utf-8",
)
with Path(sys.argv[2]).open("xb") as target:
    target.write(scene.save())
