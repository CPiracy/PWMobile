"""Shared field formats for authored scenarios before catalog resolution."""

from typing import Annotated, Literal

from pydantic import Field, NonNegativeInt, model_validator

from pwm.config.base import Model

Id = Annotated[int, Field(gt=0, lt=2**31)]
Count = Annotated[int, Field(ge=0, lt=2**31)]
Amount = Annotated[int, Field(gt=0, lt=2**63)]
Balance = Annotated[int, Field(ge=0, lt=2**63)]
IdKey = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,9}$")]
IndexKey = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]{0,9})$")]
Distance = Annotated[int | float, Field(gt=0)]
VoucherCode = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")]
Pair = Annotated[list[Count], Field(min_length=2, max_length=2)]
Point = Annotated[list[int | float], Field(min_length=3, max_length=3)]


class Window(Model):
    """UTC interval with an exclusive upper bound."""

    starts_at: NonNegativeInt
    ends_at: Annotated[int, Field(lt=2**53)]

    @model_validator(mode="after")
    def increasing(self):
        """Require an interval with positive duration.

        Returns:
            Validated interval.

        Raises:
            ValueError: End time is not after start time.
        """
        if self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be later than starts_at")
        return self


class Area(Model):
    """Spherical objective or interaction area."""

    position: Point
    radius: Distance


class NullMarker(Model):
    """Preserve explicit nulls from JSON independently of missing optional keys."""

    json_null: Literal[True]


class ItemAmount(Model):
    """Quantity of a single catalog item."""

    item_id: Id
    quantity: Id
