"""Measure fields present in the local Global 17990 payload corpus."""

import argparse
from collections import Counter, defaultdict
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
from google.protobuf.descriptor import FieldDescriptor
from grpc_tools import protoc

from protocol.examples import PACKETS


PREFIX = "pwmobile.global17990."


def load_schemas(*, descriptor_set=None):
    """Compile the reconstructed local schemas.

    Args:
        descriptor_set: Optional new file for the compiled FileDescriptorSet.

    Returns:
        Isolated descriptor pool and all declared field names.
    """
    root = Path(__file__).resolve().parent
    with TemporaryDirectory() as directory:
        path = Path(directory) / "global_17990.pb"
        schemas = sorted(str(schema) for schema in root.glob("global_17990_*.proto"))
        status = protoc.main([
            "protoc", f"--proto_path={root}", f"--descriptor_set_out={path}", *schemas,
        ])
        if status:
            raise RuntimeError(f"protoc exited with status {status}")
        descriptors = descriptor_pb2.FileDescriptorSet.FromString(path.read_bytes())
    pool = descriptor_pool.DescriptorPool()
    pending = []
    for schema in descriptors.file:
        pending.extend(pool.Add(schema).message_types_by_name.values())
    fields = set()
    while pending:
        message = pending.pop()
        fields.update(field.full_name.removeprefix(PREFIX) for field in message.fields)
        pending.extend(message.nested_types)
    if descriptor_set is not None:
        with descriptor_set.open("xb") as stream:
            stream.write(descriptors.SerializeToString(deterministic=True))
    return pool, fields


def observed_fields(packet):
    """Collect names explicitly present in a decoded message and its children.

    Args:
        packet: Decoded local Protobuf message.

    Returns:
        Unique field names qualified by their declaring message.
    """
    fields = set()
    for field, value in packet.ListFields():
        fields.add(field.full_name.removeprefix(PREFIX))
        if field.message_type is not None:
            for child in value if field.is_repeated else (value,):
                fields.update(observed_fields(child))
    return fields


def field_counts(pool, rows):
    """Compare top-level declaration counts without inferring wire tags.

    Args:
        pool: Compiled descriptor pool.
        rows: Request or response inventory from command_coverage.

    Yields:
        Message ID, local type, schema count and optional client field count.
    """
    for row in rows:
        packet = PACKETS.get(str(row["id"]))
        if packet is None:
            continue
        name = packet["message"]
        schema = pool.FindMessageTypeByName(PREFIX + name)
        fields = row["fields"]
        yield row["id"], name, len(schema.fields), None if fields is None else len(fields)


NESTED_TYPES = {
    "_CARD_BATTLEARRAY": "RuneArray",
    "_CARD_DATA": "RuneCard",
    "_DARKSHADOWDOOR": "SoloDoorChoices.Door",
    "_DARKSHADOW_FIGHTDATA": "SoloFloorSnapshot.Progress",
    "_EIDOLON": "EidolonSlot",
    "_EIDOLON_FANZHI_INFO": "EidolonBreeding",
    "_EIDOLON_SKILL": "EidolonSkill",
    "_FAIRY": "FairySlot",
    "_FAIRY_JINHUA_INFO": "FairyEvolution",
    "_HOME_BESTIAL_DATA": "HomeAnimal",
    "_HOME_BLACK_DATA": "HomeBlockedPlayer",
    "_HOME_ELEMENT": "HomeElement",
    "_HOME_EMPLOYEE_DATA": "HomeEmployee",
    "_HOME_EXTERIOR_DATA": "HomeExterior",
    "_HOME_FUNCTION": "HomeFunction",
    "_HOME_FURNITURE": "HomeFurniture",
    "_HOME_GIFT_DATA": "HomeGift",
    "_HOME_GUEST_DATA": "HomeGuest",
    "_HOME_HORDE_DATA": "HomeHorde",
    "_HOME_LANDLOAD": "HomeOwner",
    "_HOME_LOG": "HomeLog",
    "_HOME_PERMISSION": "HomePermission",
    "_HOME_PRODUCE_ADDED_OF_ITEM": "HomeProductionBoost",
    "_HOME_PRODUCE_DATA": "HomeProduction",
    "_HOME_PRODUCE_WORKER": "HomeWorker",
    "_HOME_ZONE": "HomeZone",
    "_ITEM": "ItemStack",
    "_MISSION": "Mission",
    "_MISSION_TARGET": "MissionTarget",
    "_OPERATE_BUILDING_DATA": "HomeBuildingOperation",
    "_P2PSALE_CUSTOM_INFO": "RiversideOffer",
    "_P2PSALE_REVIEW_INFO": "RiversideReview",
    "_SERVANT_DATA": "PneumaCard",
}


SCALAR_TYPES = {
    FieldDescriptor.TYPE_INT32: "int", FieldDescriptor.TYPE_UINT32: "uint",
    FieldDescriptor.TYPE_INT64: "long", FieldDescriptor.TYPE_UINT64: "ulong",
    FieldDescriptor.TYPE_FLOAT: "float", FieldDescriptor.TYPE_DOUBLE: "double",
    FieldDescriptor.TYPE_BOOL: "bool", FieldDescriptor.TYPE_STRING: "string",
    FieldDescriptor.TYPE_BYTES: "byte[]",
}
NAMED_TYPES = {PREFIX + local: name for name, local in NESTED_TYPES.items()}
NAMED_TYPES[PREFIX + "EidolonSelectionResult.Result"] = "GC_EIDOLON_FIGHT.RET_TYPE"


def client_field_type(field):
    """Return a known client declaration type, preserving repeated fields."""
    named = field.message_type or field.enum_type
    kind = NAMED_TYPES.get(named.full_name) if named else SCALAR_TYPES.get(field.type)
    return f"List<{kind}>" if kind and field.is_repeated else kind


def nested_field_layouts(pool, listing):
    """Compare nested records separately from the count of their parent fields.

    Args:
        pool: Compiled descriptor pool.
        listing: Local Global type listing.

    Yields:
        Schema name, client name and type lists in declaration order.
        An absent client declaration yields None instead of an empty list.
    """
    layouts = {}
    active = None
    for line in listing.splitlines():
        if line.startswith("public class _"):
            name = line.split()[2]
            active = name if name in NESTED_TYPES else None
            if active:
                if active in layouts:
                    raise ValueError(f"Ambiguous type declaration: {active}")
                layouts[active] = []
        elif active and line.strip() == "}":
            active = None
        elif active:
            match = re.match(r"\s*private (.+?) m_(?!isHave_)\w+;", line)
            if match:
                layouts[active].append(match.group(1))
    for name, local in NESTED_TYPES.items():
        descriptor = pool.FindMessageTypeByName(PREFIX + local)
        yield local, name, list(map(client_field_type, descriptor.fields)), layouts.get(name)


def field_shapes(pool, rows):
    """Compare complete field layouts without treating listing order as wire order.

    Args:
        pool: Compiled descriptor pool.
        rows: Request or response inventory from command_coverage.

    Yields:
        Message ID and surplus type names in the schema and client, respectively.
        Skip unequal totals, absent listings and unsupported types.
    """
    kinds = set(SCALAR_TYPES.values()) | set(NAMED_TYPES.values())
    supported = kinds | {f"List<{kind}>" for kind in kinds}
    for row in rows:
        packet = PACKETS.get(str(row["id"]))
        if packet is None or row["fields"] is None:
            continue
        fields = pool.FindMessageTypeByName(PREFIX + packet["message"]).fields
        if len(fields) != len(row["fields"]):
            continue
        client = Counter(text.partition(" ")[0] for text in row["fields"])
        if not client.keys() <= supported:
            continue
        schema = Counter(map(client_field_type, fields))
        if None in schema:
            continue
        yield row["id"], sorted((schema - client).elements()), sorted((client - schema).elements())


def field_evidence(pool, reviews, packets):
    """Group observed fields by the outcome of each request or by response direction.

    Args:
        pool: Compiled descriptor pool.
        reviews: Request case outcomes indexed by message number.
        packets: Selected entries from the local example corpus.

    Returns:
        Overlapping sets of observed fields by case outcome.
    """
    evidence = defaultdict(set)
    for number, packet in packets.items():
        descriptor = pool.FindMessageTypeByName(PREFIX + packet["message"])
        cls = message_factory.GetMessageClass(descriptor)
        outcomes = reviews.get(number, {}).get("cases", {})
        for name, case in packet["cases"].items():
            outcome = ("response" if packet["direction"] == "server_to_client"
                       else outcomes.get(name, "unchecked"))
            body = bytes.fromhex(" ".join(case["body_hex"]))
            evidence[outcome].update(observed_fields(cls.FromString(body)))
    return evidence


def main():
    """List unexercised schema fields without treating them as gameplay failures."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--descriptor-set", type=Path, help="Export local schemas to a new .pb file")
    parser.add_argument("--inventory", type=Path, nargs="+", default=[],
                        help="Compare top-level counts with command_coverage JSON files")
    parser.add_argument("--client-types", type=Path, help="Compare nested record sizes with a local type listing")
    args = parser.parse_args()
    try:
        pool, declared = load_schemas(descriptor_set=args.descriptor_set)
    except FileExistsError:
        parser.error("Choose a new file for the descriptor set")
    reviews = json.loads(Path(__file__).with_name("global_17990_reviews.json").read_text(encoding="utf-8"))
    evidence = field_evidence(pool, reviews, PACKETS)
    observed = set().union(*evidence.values())
    print("Opcodes", len(PACKETS), "examples", sum(len(p["cases"]) for p in PACKETS.values()))
    print("Declared fields", len(declared), "observed", len(observed))
    print("Fields by case outcome (overlap allowed)", {key: len(evidence[key]) for key in sorted(evidence)})
    other = set().union(*(fields for key, fields in evidence.items() if key != "rejected"))
    for name in sorted(evidence["rejected"] - other):
        print("Only in rejected examples", name)
    for name in sorted(declared - observed):
        print("Missing example", name)
    if args.client_types:
        listing = args.client_types.read_text(encoding="utf-8-sig")
        for local, name, schema, client in nested_field_layouts(pool, listing):
            size = None if client is None else len(client)
            print("Nested fields", local, name, "schema", len(schema), "client", size)
            if size == len(schema) and schema != client:
                print("Nested declaration order differs", local, "schema", schema, "client", client)
    for path in args.inventory:
        rows = json.loads(path.read_text(encoding="utf-8"))
        counts = list(field_counts(pool, rows))
        print(path.name, "matched IDs", len(counts))
        shapes = list(field_shapes(pool, rows))
        print("Field layouts compared", len(shapes), "skipped", len(counts) - len(shapes))
        for number, extra, missing in shapes:
            if extra or missing:
                print("Field type mismatch", number, "schema surplus", extra, "client surplus", missing)
        for number, name, local, client in counts:
            if local != client:
                print("Field count mismatch", number, name, "schema", local, "client", client)


if __name__ == "__main__":
    main()
