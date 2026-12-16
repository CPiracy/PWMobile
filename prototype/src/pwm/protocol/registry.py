"""Load an optional local Global command map without packaging client data."""

import json
from hashlib import sha256

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
from google.protobuf.message import DecodeError

_EXPECTED = {
    "global17990.proto.pb": "aa030f2f0b831f787369f0208323e8fb835097f569096a22af9e629a4564badd",
    "global17990.json": "f9fc124e52c2575cfba99bfa61cf5544e760c797c71ffac1e6f519102aad4fbb",
}
_ENUM_DIGEST = "ccd04670ac709908575b1793900dd20bd2f6608f1cb936c4a9e3196749d9db74"


def load_registry(directory):
    """Build an isolated registry from the reviewed pair of local artifacts.

    Args:
        directory: Output directory from the Global 17990 recovery tool.

    Returns:
        Mapping from numeric commands to generated message classes.

    Raises:
        ValueError: A file does not match the reviewed client schema.
        OSError: Either artifact is unavailable.
    """
    enriched = any((directory / f"global17990-enums.{suffix}").exists() for suffix in ("json", "proto.pb"))
    artifacts = {}
    for filename, digest in _EXPECTED.items():
        name = filename
        if enriched:
            name = filename.replace("global17990.", "global17990-enums.")
            if name.endswith(".pb"):
                digest = _ENUM_DIGEST
        data = (directory / name).read_bytes()
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"Unexpected Global 17990 schema file: {name}")
        artifacts[filename] = data
    pool = descriptor_pool.DescriptorPool()
    for file in descriptor_pb2.FileDescriptorSet.FromString(artifacts["global17990.proto.pb"]).file:
        pool.Add(file)
    return {
        int(number): message_factory.GetMessageClass(pool.FindMessageTypeByName(name))
        for number, name in json.loads(artifacts["global17990.json"]).items()
    }


def valid_request(registry, number, payload):
    """Check a decoded client payload without rewriting it before dispatch.

    Args:
        registry: Local message classes keyed by command.
        number: Incoming command number.
        payload: Unmasked Protobuf bytes.

    Returns:
        True for known client messages with no unknown fields, including nested fields.
    """
    cls = registry.get(number)
    if cls is None or not cls.DESCRIPTOR.name.startswith("CG_"):
        return False
    try:
        message = cls.FromString(payload)
        encoded = message.SerializeToString()
        message.DiscardUnknownFields()
        return encoded == message.SerializeToString()
    except (DecodeError, UnicodeError, ValueError):
        return False
