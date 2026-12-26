"""Typed configuration for personal homestead operations."""

from typing import Annotated, Literal

from pydantic import Field, model_validator

from pwm.config.base import Model
from pwm.config.profile_fields import Balance, Id, ItemAmount


class HomeProduction(Model):
    """One seed and its native home facility."""

    zone: Id
    guid: Id
    facility_id: Id
    seed: Id
    resource: Literal[0, 1, 2]
    duration: Id
    expires_after: Id
    output: Id
    guest_output: Id

    @model_validator(mode="after")
    def check_yield(self):
        """Keep enough production in a job for its owner to collect."""
        if self.guest_output >= self.output:
            raise ValueError("A guest share must be smaller than the full harvest")
        return self


class HomeConstruction(Model):
    """One level-two upgrade and its required resources."""

    previous_guid: Id
    previous_id: Id
    next_guid: Id
    next_id: Id
    material: ItemAmount
    required_resources: Annotated[list[Balance], Field(min_length=3, max_length=3)]
    raises_home_level: bool = False


class HomeWork(Model):
    """Configure the home tutorial and a bounded set of repeatable activities."""

    production: Annotated[list[HomeProduction], Field(min_length=1)]
    construction: Annotated[list[HomeConstruction], Field(min_length=1)]
    unlock_material: ItemAmount
    resource_limit: Id
    initial_atmosphere: Id
    atmosphere_limit: Id
    atmosphere_gain: Id
    atmosphere_interval: Id
    donated_item: Id
    donation_contribution: Id
    study_cost: Id
    fortune_cost: Id
    prayer_cost: Id
    study_item: Id
    fortune_results: Annotated[list[Id], Field(min_length=1)]
    prayer_attribute: Id
    prayer_value: Id
    prayer_seconds: Id

    @model_validator(mode="after")
    def check_facilities(self):
        """Reject ambiguous zone and building identities."""
        jobs = self.production
        builds = self.construction
        groups = (
            [entry.zone for entry in jobs],
            [entry.seed for entry in jobs],
            [entry.guid for entry in jobs]
            + [guid for entry in builds for guid in (entry.previous_guid, entry.next_guid)],
            self.fortune_results,
        )
        if any(len(set(group)) != len(group) for group in groups) or any(entry.zone <= 1 for entry in jobs):
            raise ValueError("Home work requires distinct facilities, seeds, zones and fortunes")
        if (
            self.initial_atmosphere > self.atmosphere_limit
            or max(self.study_cost, self.fortune_cost, self.prayer_cost) > self.atmosphere_limit
            or any(max(entry.required_resources) > self.resource_limit for entry in builds)
        ):
            raise ValueError("Home operation costs must stay within the configured balances")
        return self

    @property
    def required_items(self):
        """Return backpack templates needed to run the compiled facilities."""
        return {
            self.unlock_material.item_id,
            self.donated_item,
            *(entry.seed for entry in self.production),
            *(entry.material.item_id for entry in self.construction),
        }
