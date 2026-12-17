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
        (1589, "Offline Lab\n127.0.0.1:19545"),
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


def build(data):
    """Return one modified scene, refusing unknown layouts before reading any offsets."""
    if sha256(data).hexdigest() != LEVEL_SHA256:
        raise ValueError("Expected Global 252 level0")
    scene = next(iter(UnityPy.load(data).files.values()))
    objects = scene.objects
    copy_panel(objects)
    for identifier, active in ((131, False), (141, False), (1080, True), (1081, False), (1035, False), (1096, False)):
        obj = objects[identifier]
        raw = obj.data or obj.get_raw_data()
        obj.set_raw_data(raw[:-1] + bytes([active]))
    bind_gate(scene)
    bind_labels(scene)
    return scene.save()


if __name__ == "__main__":
    with ZipFile(sys.argv[1]) as apk:
        output = build(apk.read("assets/bin/Data/level0"))
    with Path(sys.argv[2]).open("xb") as target:
        target.write(output)
