"""Adapt the embedded Global 252 UpdateTip for a local, fixed-account exercise."""

import sys
from copy import copy
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack_from
from zipfile import ZipFile

import UnityPy

LEVEL_SHA256 = "0b2322cce9da9461ca9bee389dc780b10c1237998e8263dad4f612ba1fc5ae16"
COPY_BASE = 1000


def string(value):
    """Serialize a UTF-8 string using Unity's four-byte alignment."""
    data = value.encode("utf-8")
    return pack("<I", len(data)) + data + bytes(-len(data) % 4)


def subtree(objects, identifier):
    """Enumerate one GameObject, its components and their child hierarchy."""
    yield identifier
    components = objects[identifier].read().m_Component
    for ref in components:
        yield ref.component.m_PathID
    transform = objects[components[0].component.m_PathID].read()
    for child in transform.m_Children:
        yield from subtree(objects, objects[child.m_PathID].read().m_GameObject.m_PathID)


def references(item, data):
    """Locate only the known local references in the pinned UpdateTip layout."""
    if item.type.name == "GameObject":
        yield from range(4, 4 + 12 * unpack_from("<I", data)[0], 12)
        return
    yield 0
    if item.type.name == "Transform":
        yield from range(56, len(data), 12)
    elif item.path_id in {486, 488, 506, 575, 622, 652, 659, 700}:
        yield 44
    elif item.path_id in {548, 552, 598}:
        yield 32


def copy_panel(objects):
    """Attach the copied panel to UI Root, preserving references to shared assets."""
    ids = set(subtree(objects, 80))
    if len(ids) != 91 or max(objects) >= COPY_BASE:
        raise ValueError("Wrong UpdateTip hierarchy")
    for identifier in sorted(ids):
        item = copy(objects[identifier])
        data = bytearray(item.get_raw_data())
        for offset in references(item, data):
            file_id, target = unpack_from("<iq", data, offset)
            if file_id == 0 and target in ids:
                data[offset : offset + 12] = pack("<iq", 0, target + COPY_BASE)
        item.path_id += COPY_BASE
        item.set_raw_data(bytes(data))
        objects[item.path_id] = item
    parent = objects[282]
    raw = parent.get_raw_data()
    n = unpack_from("<i", raw, 52)[0]
    parent.set_raw_data(raw[:52] + pack("<i", n + 1) + raw[56:-12] + pack("<iq", 0, 1290) + raw[-12:])


def register(scene, script, properties):
    """Reference a MonoScript already present in the input's globalgamemanagers.assets."""
    ref = copy(scene.script_types[0])
    ref.local_identifier_in_file = script
    typ = copy(scene.objects[546].serialized_type)
    typ.script_type_index = len(scene.script_types)
    typ.script_id = bytes.fromhex(properties)
    typ.old_type_hash = typ.script_id
    scene.script_types.append(ref)
    scene.types.append(typ)
    return typ


def bind_gate(scene):
    """Let one message restore the loading bar and scene logic and hide the lesson."""
    objects = scene.objects
    typ = register(scene, 1808, "8efc57449d6745cb0bbdaa27f18a38b0")
    objects[2005] = copy(objects[1549])
    for i, target, active in ((2005, 141, True), (1549, 131, True), (1546, 1080, False)):
        obj = objects[i]
        obj.path_id = i
        obj.type_id = len(scene.types) - 1
        obj.serialized_type = typ
        obj.set_raw_data(pack("<iqiiqiiqi", 0, 1052, 1, 1, 1808, 0, 0, target, active))
    ok = objects[1036]
    ok.set_raw_data(pack("<I", 4) + ok.data[4:28] + ok.data[40:64] + ok.data[76:])
    gate = objects[1052]
    gate.set_raw_data(
        pack("<I", 4)
        + gate.data[4:16]
        + pack("<iqiqiq", 0, 2005, 0, 1549, 0, 1546)
        + gate.data[16:20]
        + string("LessonGate")
        + gate.data[-3:]
    )


def bind_labels(scene):
    """Route fixed actions through existing NGUI labels and their local click handlers."""
    objects = scene.objects
    for identifier, label in (
        (1691, "Select server"),
        (1589, ""),
        (1708, "[url=pwmlocal252://back]Exit[/url]"),
        (1654, "[url=pwmlocal252://connect]Connect[/url]"),
    ):
        obj = objects[identifier]
        length = unpack_from("<I", obj.data, 196)[0]
        obj.set_raw_data(obj.data[:196] + string(label) + obj.data[200 + ((length + 3) // 4) * 4 :])
    for button_id, link_id in ((1548, 2001), (1552, 2002)):
        button = objects[button_id]
        button.set_raw_data(button.data[:220] + pack("<q", link_id) + string("OnClick") + bytes(8))
    typ = register(scene, 4988, "3a60da921dec71dfc5cac537b39e9fa1")
    for index, owner, name in [
        (2001, 1121, "LessonNext"),
        (2002, 1186, "LessonBack"),
        (2003, 1075, "LessonBody"),
        (0, 1168, "LessonTitle"),
    ]:
        label = objects[owner]
        handles = label.data[4:28]
        if index:
            link = copy(objects[546])
            link.path_id = index
            link.type_id = len(scene.types) - 1
            link.serialized_type = typ
            link.set_raw_data(pack("<iqiiqi", 0, owner, 1, 1, 4988, 0))
            objects[index] = link
            handles += pack("<iq", 0, index)
        if owner == 1075:
            box = copy(objects[442])
            box.path_id = 2004
            box.set_raw_data(pack("<iq", 0, owner) + box.get_raw_data()[12:44] + pack("<6f", 420, 106, 0, 0, 0, 0))
            objects[2004] = box
            handles += pack("<iq", 0, 2004)
        label.set_raw_data(
            pack("<I", len(handles) // 12) + handles + label.data[28:32] + string(name) + label.data[-3:]
        )


def bind_server(scene):
    """Reuse the NGUI components registered in the embedded Global player."""
    objects = scene.objects

    def add(source, index, data, typ=None):
        obj = copy(objects[source])
        obj.path_id = index
        if typ:
            obj.type_id = scene.types.index(typ)
            obj.serialized_type = typ
        obj.set_raw_data(data)
        objects[index] = obj

    def refs(*ids):
        return pack("<i", len(ids)) + b"".join(pack("<iq", 0, i) for i in ids)

    def node(i, name, x, y, parent, children, *components):
        add(75, i, refs(i + 1, *components) + pack("<i", 5) + string(name) + bytes([0, 0, 1]))
        add(285, i + 1, pack("<iq10f", 0, i, 0, 0, 0, 1, x, y, 0, 1, 1, 1) + refs(*children) + pack("<iq", 0, parent))

    def label(i, text, width):
        raw = objects[589].get_raw_data()
        add(
            589,
            i + 2,
            pack("<iq", 0, i) + raw[12:136] + pack("<iii", width, 26, 510) + raw[148:196] + string(text) + raw[200:],
        )

    def sprite(i, atlas, name, width, height, depth, *, sliced=False):
        raw = objects[581].get_raw_data()
        add(
            581,
            i + 2,
            pack("<iq", 0, i)
            + raw[12:136]
            + pack("<iii", width, height, depth)
            + raw[148:168]
            + pack("<i", int(sliced))
            + raw[172:212]
            + pack("<q", atlas)
            + string(name)
            + raw[-8:],
        )

    def box(i, width):
        add(442, i + 3, pack("<iq", 0, i) + objects[442].get_raw_data()[12:44] + pack("<6f", width, 36, 0, 0, 0, 0))

    def component(i, owner, script, properties, fields):
        typ = register(scene, script, properties)
        add(546, i, pack("<iqiiqi", 0, owner, 1, 1, script, 0) + fields, typ)

    for index in (1545, 1620):
        line = objects[index]
        line.set_raw_data(line.data[:136] + pack("<i", 90) + line.data[140:])
    for index in (1486, 1488):
        anchor = objects[index]
        anchor.set_raw_data(anchor.data[:60] + bytes(4) + anchor.data[64:])

    button = objects[1548]
    actions = b"".join(
        pack("<iq", 0, component_id) + string(method) + bytes(8)
        for component_id, method in ((2114, "Submit"), (2125, "SaveState"), (2001, "OnClick"))
    )
    button.set_raw_data(button.data[:212] + pack("<i", 3) + actions)

    parent = objects[1288]
    raw = parent.data
    count = unpack_from("<i", raw, 52)[0]
    parent.set_raw_data(
        raw[:52] + pack("<i", count + 3) + raw[56:-12] + pack("<iqiqiq", 0, 2101, 0, 2151, 0, 2161) + raw[-12:]
    )
    node(2100, "LessonControls", 0, 0, 1288, [2111, 2121, 2131, 2141, 2171, 2181, 2191])
    node(2110, "LessonAddress", 0, 34, 2101, [], 2112, 2113, 2114)
    label(2110, "Server address", 320)
    box(2110, 336)
    fields = pack("<iq7i", 0, 2112, 0, 0, 3, 0, 0, 0, 64) + string("LessonEndpoint") + bytes(12)
    fields += (
        pack("<12f", 0.2, 0.18, 0.3, 1, 0.2, 0.18, 0.3, 0.9, 0.55, 0.55, 1, 0.5) + bytes(8) + string("127.0.0.1:19545")
    )
    component(2114, 2110, 6772, "632c87f9ad6e4fe17ce14b1142c0db10", fields)
    node(2120, "LessonRemember", 11, -8, 2101, [], 2122, 2123, 2124, 2125)
    label(2120, "Remember server", 260)
    box(2120, 300)
    component(
        2124,
        2120,
        2703,
        "8b41705298b316e02a007d6b8ad8b469",
        pack("<iiq", 0, 0, 2132) + bytes(36) + pack("<iii", 0, 1, 1) + bytes(48),
    )
    component(2125, 2120, 7245, "380453147938650c7a7d5c804208e5b8", string("LessonSaveServer"))
    node(2130, "LessonMark", -86, -8, 2101, [], 2132)
    sprite(2130, 74, "common_x_toggle_01", 23, 17, 514)
    node(2140, "LessonBox", -86, -8, 2101, [], 2142)
    sprite(2140, 74, "common_x_toggle_02", 28, 28, 508)
    node(2170, "LessonField", 0, 34, 2101, [], 2172)
    sprite(2170, 75, "Chat_bg_input_xinxi", 336, 38, 507, sliced=True)
    node(2190, "LessonOutline", 0, 34, 2101, [], 2192)
    sprite(2190, 75, "Chat_bg_input_xinxi", 340, 42, 506, sliced=True)
    outline = objects[2192]
    outline.set_raw_data(outline.data[:116] + pack("<3f", 0.54, 0.46, 0.61) + outline.data[128:])
    node(2180, "LessonStatus", 0, 70, 2101, [], 2182)
    label(2180, "Offline Lab", 420)
    for i, action, active in ((2150, "Show", True), (2160, "Hide", False)):
        node(i, "Lesson" + action, 0, 0, 1288, [], i + 2)
        add(1549, i + 2, pack("<iqiiqiiqi", 0, i, 1, 1, 1808, 0, 0, 2100, active), objects[1549].serialized_type)


def build(data):
    """Return one modified scene, refusing unknown layouts before reading any offsets."""
    if sha256(data).hexdigest() != LEVEL_SHA256:
        raise ValueError("Expected Global 252 level0")
    scene = next(iter(UnityPy.load(data).files.values()))
    objects = scene.objects
    copy_panel(objects)
    for identifier, active in ((131, False), (141, False), (1080, True), (1081, False)):
        obj = objects[identifier]
        raw = obj.data or obj.get_raw_data()
        obj.set_raw_data(raw[:-1] + bytes([active]))
    bind_gate(scene)
    bind_labels(scene)
    bind_server(scene)
    return scene.save()


if __name__ == "__main__":
    with ZipFile(sys.argv[1]) as apk:
        output = build(apk.read("assets/bin/Data/level0"))
    with Path(sys.argv[2]).open("xb") as target:
        target.write(output)
