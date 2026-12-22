"""Shared validation rules for world settings and optional exercises."""

import json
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
