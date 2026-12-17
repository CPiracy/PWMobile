"""Build the offline Global 252 navigation exercise in a separate working directory."""

import sys
from copy import copy
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack_from
from zipfile import ZipFile

import UnityPy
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


def sprite(i, title, x, y, atlas, s, w, h, depth, sliced=0):
    node(i, title, x, y, [i + 2])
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


def label(i, title, x, y, w, h, txt, *, interactive=True):
    node(i, title, x, y, [i + 2, i + 3, i + 4] if interactive else [i + 2])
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


move(1288, 0, 0)
move(1310, 0, 0)
put(1626, 136, "ii", 574, 360)
move(1378, 0, 146)
move(1322, 0, -132)
active(1193, False)
move(1247, -134, 0)
for i in [1581, 1717]:
    put(i, 136, "i", 252)
for i in [1442, 1443]:
    put(i, 44, "f", 252)
for i in [1654, 1708]:
    put(i, 136, "i", 248)
for i in [1545, 1620]:
    put(i, 136, "i", 78)
move(1245, 172, 0)
move(1306, -344, 0)
for j in [1486, 1488]:
    put(j, 12, "i", 0)
for j, text in [
    (1691, "Выбор сервера"),
    (1654, "[url=pwmlocal252://connect]Подключиться[/url]"),
]:
    raw = o[j].data
    length = unpack_from("<i", raw, 196)[0]
    o[j].set_raw_data(raw[:196] + string(text) + raw[200 + ((length + 3) // 4) * 4 :])
sprite(2320, "Gold", 0, -132, 74, "tongyong_btn_anniu02", 254, 56, 12, 1)
label(2330, "Single", 0, -132, 250, 50, "")
sprite(2340, "Cross", 246, 146, 74, "common_x_button_close_01", 52, 52, 15)
label(2350, "Close", 246, 146, 52, 50, "")
for j, y in enumerate([90, 44, 0, -44, -81]):
    label(2400 + j * 10, "Row" + str(j), 0, y, 534, 40, "")
for j, y in enumerate([44, 0, -44]):
    for k in range(2):
        i = 2500 + j * 20 + k * 10
        sprite(
            i,
            "Field" + str(i),
            0,
            y,
            75,
            "Chat_bg_input_xinxi",
            444 - k * 4,
            38 - k * 4,
            30 + k,
            1,
        )
        if k == 0:
            put(i + 2, 116, "3f", 0.54, 0.46, 0.61)
sprite(2700, "Action", 134, -132, 74, "tongyong_btn_anniu02", 252, 56, 16, 1)
for k in range(2):
    sprite(
        2710 + 10 * k,
        "Digest" + str(k),
        0,
        11,
        75,
        "Chat_bg_input_xinxi",
        364 - k * 4,
        140 - k * 4,
        30 + k,
        1,
    )
put(2712, 116, "3f", 0.54, 0.46, 0.61)
for j in range(4):
    label(2800 + j * 10, f"Hex{j}", 0, 53 - j * 28, 350, 28, "", interactive=False)
label(2730, "Host", 0, 109, 480, 26, "", interactive=False)
label(2740, "Error", 0, 80, 480, 26, "", interactive=False)
sprite(2600, "Box", -168, -44, 74, "common_x_toggle_02", 32, 32, 40)
sprite(2610, "Tick", -168, -44, 74, "common_x_toggle_01", 28, 21, 42)
move(1246, 134, 0)
for i in [
    1036,
    1037,
    2320,
    2330,
    2340,
    2350,
    2500,
    2510,
    2520,
    2530,
    2540,
    2550,
    2600,
    2610,
    2700,
    2710,
    2720,
]:
    switch(i)
for i in [2320, 2330, 2500, 2510, 2600]:
    active(i, 1)
for j, text in [
    (2332, "[url=pwmlocal252://connect]Подключиться[/url]"),
    (2352, "[url=pwmlocal252://close]×[/url]"),
    (2412, "[url=pwmlocal252://sample]127.0.0.1:19545[/url]"),
    (2432, "[url=pwmlocal252://remember]Запомнить сервер[/url]"),
]:
    raw = o[j].data
    o[j].set_raw_data(raw[:196] + string(text) + raw[200:])
with Path(sys.argv[2]).open("xb") as target:
    target.write(scene.save())
