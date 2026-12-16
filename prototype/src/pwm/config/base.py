"""Shared validation rules for world settings and optional exercises."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

Name = Annotated[str, Field(min_length=1)]


class Model(BaseModel):
    """Reject implicit type changes, nonfinite numbers and unknown options."""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False, validate_assignment=True)
