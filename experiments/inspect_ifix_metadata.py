#!/usr/bin/env python3
"""Read metadata for the saved Global 1.799.0 and RU 1.781.3 IFix patches."""

import argparse
import hashlib
import json
from pathlib import Path
import struct


MAGIC = 0x02EB3A714B3F526F
PATCH_PATH = "ResData/IFix/Assembly-CSharp.patch.bytes"
CHECKED_TYPES = {
    "ActiveSceneLogic", "BlockPolesAsyncInfo", "GameManager", "GameSceneLogic",
    "GC_CREATE_NPC_Handler", "GC_CREATE_SCENE_GATHER_Handler", "GC_COPYSCENE_RESULT_Handler",
    "GC_ENTER_SCENE_Handler", "GC_SYNC_AIRWALL_INFO_Handler", "GC_SYNC_GAMECONFIG_Handler",
    "LaunchSceneLogic", "LoginData", "NetManager", "NetworkLogic", "ObjManager",
    "PacketDispatcher", "SceneABLoader", "SceneData", "ServerChooseWindow", "SocketAPI",
}


class Reader:
    """The subset of BinaryReader used by these patches."""

    def __init__(self, data):
        self.data = data
        self.pos = 0
        self.types = []

    def read(self, size):
        end = self.pos + size
        if size < 0 or end > len(self.data):
            raise ValueError(f"read outside file at {self.pos:#x}, size={size}")
        start, self.pos = self.pos, end
        return self.data[start:end]

    def integer(self):
        return struct.unpack("<i", self.read(4))[0]

    def count(self, minimum_item_size=1):
        value = self.integer()
        if value < 0 or value > (len(self.data) - self.pos) // minimum_item_size:
            raise ValueError(f"invalid count {value} at {self.pos - 4:#x}")
        return value

    def boolean(self):
        value = self.read(1)[0]
        if value > 1:
            raise ValueError(f"invalid bool {value} at {self.pos - 1:#x}")
        return bool(value)

    def string(self):
        size = 0
        for shift in range(0, 35, 7):
            octet = self.read(1)[0]
            size |= (octet & 0x7F) << shift
            if octet < 0x80:
                return self.read(size).decode("utf-8")
        raise ValueError(f"invalid string length at {self.pos - 5:#x}")

    def type_name(self):
        index = self.integer()
        if not 0 <= index < len(self.types):
            raise ValueError(f"invalid type index {index} at {self.pos - 4:#x}")
        return self.types[index]

    def method(self):
        is_generic = self.boolean()
        declaring_type = self.type_name()
        name = self.string()
        generic_types = [self.type_name() for _ in range(self.count(4))] if is_generic else []
        params = []
        for _ in range(self.count()):
            params.append(self.string() if is_generic and self.boolean() else self.type_name())
        return {
            "type": declaring_type.split(", ", 1)[0],
            "name": name,
            "generic_count": len(generic_types),
            "parameter_types": [param.split(", ", 1)[0] for param in params],
        }


def uses_checked_type(method):
    return method["type"].rsplit(".", 1)[-1].rsplit("+", 1)[-1] in CHECKED_TYPES


def inspect(data):
    reader = Reader(data)
    if struct.unpack("<Q", reader.read(8))[0] != MAGIC:
        raise ValueError("unexpected IFix magic")
    bridge_type = reader.string().split(", ", 1)[0]
    reader.types = [reader.string() for _ in range(reader.count())]
    vm_method_count = reader.count(8)
    instruction_counts = []
    exception_counts = []
    for _ in range(vm_method_count):
        instruction_count = reader.count(8)
        instruction_counts.append(instruction_count)
        reader.read(instruction_count * 8)
        exception_count = reader.count(24)
        exception_counts.append(exception_count)
        reader.read(exception_count * 24)

    extern_methods = [reader.method() for _ in range(reader.count(10))]
    vm_string_count = reader.count()
    for _ in range(vm_string_count):
        reader.string()
    extern_field_count = reader.count(6)
    for _ in range(extern_field_count):
        has_extra_fields = reader.boolean()
        reader.type_name()
        reader.string()
        if has_extra_fields:
            reader.type_name()
            reader.integer()
    static_field_count = reader.count(8)
    for _ in range(static_field_count):
        reader.type_name()
        reader.integer()

    anonymous_type_count = reader.count()
    if anonymous_type_count:
        raise ValueError(f"unexpected anonymous types at {reader.pos - 4:#x}: {anonymous_type_count}")
    wrapper_manager = reader.string().split(", ", 1)[0]
    id_map_suffix = reader.string()
    binding_table_offset = reader.pos
    bindings = []
    for _ in range(reader.count(14)):
        offset = reader.pos
        method = reader.method()
        vm_index = reader.integer()
        if not 0 <= vm_index < vm_method_count:
            raise ValueError(f"invalid VM index {vm_index} in binding at {offset:#x}")
        bindings.append({"offset": hex(offset), **method, "vm_index": vm_index})
    added_type_count = reader.count()
    if added_type_count or reader.pos != len(data):
        raise ValueError(f"unexpected tail at {reader.pos:#x}, added types={added_type_count}")

    return {
        "bytes": len(data),
        "md5": hashlib.md5(data, usedforsecurity=False).hexdigest().upper(),
        "sha256": hashlib.sha256(data).hexdigest(),
        "magic": hex(MAGIC),
        "bridge_type": bridge_type,
        "external_type_count": len(reader.types),
        "vm_method_count": vm_method_count,
        "instruction_counts": instruction_counts,
        "exception_counts": exception_counts,
        "extern_method_count": len(extern_methods),
        "checked_types": sorted(CHECKED_TYPES),
        "checked_type_externs": [method for method in extern_methods if uses_checked_type(method)],
        "vm_string_count": vm_string_count,
        "extern_field_count": extern_field_count,
        "static_field_count": static_field_count,
        "anonymous_type_count": anonymous_type_count,
        "wrapper_manager": wrapper_manager,
        "id_map_suffix": id_map_suffix,
        "binding_table_offset": hex(binding_table_offset),
        "binding_count": len(bindings),
        "bindings": bindings,
        "checked_type_bindings": [method for method in bindings if uses_checked_type(method)],
        "added_type_count": added_type_count,
        "end_offset": hex(reader.pos),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("patch", type=Path)
    parser.add_argument("--manifest", type=Path, help="saved Update.info")
    args = parser.parse_args()
    try:
        result = inspect(args.patch.read_bytes())
        if args.manifest:
            manifest = json.loads(args.manifest.read_text(encoding="utf-8-sig"))
            entry = manifest.get(PATCH_PATH) if isinstance(manifest, dict) else None
            if (not isinstance(entry, dict) or entry.get("size") != result["bytes"]
                    or str(entry.get("md5", "")).upper() != result["md5"]):
                raise ValueError("patch size or MD5 differs from Update.info")
            result["manifest_match"] = True
    except (OSError, ValueError, struct.error) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
