"""Shared validation rules for world settings and optional exercises."""

import json
import tomllib
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

Name = Annotated[str, Field(min_length=1)]


class Model(BaseModel):
    """Reject implicit type changes, nonfinite numbers and unknown options."""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False, validate_assignment=True)


def _unique_fields(pairs):
    """Reject duplicate fields before converting the object to a dictionary.

    Args:
        pairs: Key and value pairs in source order.

    Returns:
        The decoded object.

    Raises:
        ValueError: The same key occurs twice in one object.
    """
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f"Duplicate JSON field {key!r}")
        fields[key] = value
    return fields


def read_json_profile(path, *, encoding="utf-8"):
    """Read an unambiguous JSON document with its source path in diagnostics.

    Args:
        path: Operator-supplied profile file.
        encoding: Text encoding expected by this profile.

    Returns:
        Decoded JSON value.

    Raises:
        ValueError: Invalid encoding, JSON syntax or repeated field.
        OSError: The file could not be read.
    """
    try:
        return json.loads(path.read_text(encoding=encoding), object_pairs_hook=_unique_fields)
    except ValueError as error:
        raise ValueError(f"{path}: {error}") from error


def resolve_configured_path(path):
    """Resolve an authored filename without platform-dependent NUL truncation.

    Args:
        path: Filename relative to the owning document or an absolute path.

    Returns:
        Absolute path with filesystem links resolved where possible.

    Raises:
        ValueError: A filename contains a null character.
        OSError: The filesystem could not resolve the path.
    """
    if "\x00" in str(path):
        raise ValueError("Embedded null character in filename")
    return path.resolve()


def read_profile_document(path):
    """Read an authored TOML or legacy JSON document without duplicate fields.

    Args:
        path: Operator-selected local file, with a .toml suffix for TOML.

    Returns:
        The decoded document before application-specific validation.

    Raises:
        ValueError: Invalid encoding, syntax or duplicate fields.
        OSError: The file could not be read.
    """
    if path.suffix.lower() != ".toml":
        return read_json_profile(path, encoding="utf-8-sig")
    try:
        return tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as error:
        raise ValueError(f"{path}: {error}") from error
