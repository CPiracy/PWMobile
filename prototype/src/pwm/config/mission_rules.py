"""Bind authored objective parameters to unambiguous mounted quest routes."""

import math
from dataclasses import dataclass, replace
from graphlib import TopologicalSorter
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter, ValidationError, model_validator

from pwm.config.base import Model, Name
from pwm.config.mission_access import MissionAccess
from pwm.config.mission_areas import load_area_prerequisites
from pwm.config.mission_catalog import (
    linearize_prerequisites,
    localized_rows,
    predecessor_links,
    private_arrival_point,
    private_departure_point,
    profession_column,
    read_mission_contacts,
    read_mission_links,
    read_mission_server_rows,
    survey_destination,
    unconditional_predecessors,
)
from pwm.config.mission_choices import mounted_choice_routes
from pwm.config.mission_destinations import validate_portal_arrival
from pwm.config.mission_dialogues import (
    REPORT_ONLY_DIALOGUE_TYPES,
    REVIEWED_DIALOGUE_TYPES,
    additional_conversation_checks,
    dialogue_event_npcs,
    dialogue_membership,
    manual_report_client_contacts,
    mounted_dialogue_events,
    report_only_dialogue_npc,
    review_manual_dialogues,
    review_report_only_dialogues,
    reviewed_dialogue_npcs,
)
from pwm.config.mission_encounters import BattleAdmission, report_battle_contact, verify_battle_admission
from pwm.config.mission_escorts import escort_routes, load_escort_prerequisites
from pwm.config.mission_letters import read_letter_sources
from pwm.config.mission_levels import read_personal_level_sources
from pwm.config.mission_pickups import PickupAction, load_pickup_prerequisites
from pwm.config.mission_training import training_contacts, training_route
from pwm.config.mission_walk_reports import PUBLIC_REPORT_WALK_TYPES, verify_public_walk_reports
from pwm.config.mission_workshop import workshop_contact
from pwm.config.open_defeats import OpenDefeatType, defeat_catalog, verified_open_defeat
from pwm.config.profile_fields import Balance, Count, Distance, Id, ItemAmount, Point
from pwm.config.quests import (
    Arrival,
    ChooseBranch,
    ClientAccept,
    Copy,
    DistinctMissionIds,
    Immediate,
    MissionId,
    MountRide,
    PaySilver,
    ProfessionItems,
    ReachLevel,
    ReadMessage,
    RefineGear,
    RefinementPrerequisite,
    Speak,
    Wait,
)
from pwm.config.scenario import decode_nulls
from pwm.config.starter_missions import fixed_reward, grounded_objective, mission_documents
from pwm.events import record
from pwm.game.global_game import SceneNpc, valid_position
from pwm.game.global_missions import MissionArea


class Spawn(Model):
    """One private opponent anchored at an offset from the mounted objective."""

    server_id: Id
    offset: Annotated[list[int | float], Field(min_length=2, max_length=2)]


class SourceSpawn(Model):
    """One reviewed catalog placement with a checked approach from the previous point."""

    server_id: Id
    source_placement_id: Id
    scene_class: Id
    npc_data_id: Id
    position: Point
    approach: list[Point]

    @model_validator(mode="after")
    def valid_source_position(self):
        """Reject absent or non-finite world positions before loading the scene."""
        if not valid_position(self.position) or tuple(self.position) in ((0, 0, 0), (-1, -1, -1)):
            raise ValueError("Invalid source defeat placement position")
        if any(not valid_position(point) for point in self.approach):
            raise ValueError("Invalid source defeat approach position")
        return self


class Defeat(Model):
    """Authored collection count and award per matching defeat."""

    count: Id
    per_defeat: Id
    spawn: Annotated[list[Spawn | SourceSpawn], Field(min_length=1)]
    open_defeat_type: OpenDefeatType | None = None
    open_defeat_hp: Id | None = None
    source_return: list[Point] | None = None

    @model_validator(mode="after")
    def consistent_open_targets(self):
        """Require one checked actor for each defeat in an opted-in open quest.

        Returns:
            The validated encounter fields.

        Raises:
            ValueError: Open targets lack their mounted type, health or distinct actor identities.
        """
        sources = [spawn for spawn in self.spawn if isinstance(spawn, SourceSpawn)]
        if sources:
            if (
                len(sources) != len(self.spawn)
                or self.open_defeat_type is None
                or self.source_return is None
                or len({spawn.source_placement_id for spawn in sources}) != len(sources)
                or any(not valid_position(point) for point in self.source_return)
            ):
                raise ValueError("Source defeat placements require a distinct reviewed open route and return path")
        elif self.source_return is not None:
            raise ValueError("A source return path requires source defeat placements")
        if self.open_defeat_type is None and self.open_defeat_hp is None:
            return self
        positions = [tuple(spawn.position if isinstance(spawn, SourceSpawn) else spawn.offset) for spawn in self.spawn]
        if (
            self.open_defeat_type is None
            or self.open_defeat_hp is None
            or self.per_defeat != 1
            or self.count != len(self.spawn)
            or len({spawn.server_id for spawn in self.spawn}) != self.count
            or len(set(positions)) != self.count
        ):
            raise ValueError("An open defeat requires one distinct personal actor per count")
        return self


class LootAction(Model):
    """Bind a collection objective to the mounted target NPC."""

    loot: Defeat


class Reach(Model):
    """Use a mounted objective or delivery location for a grounded action."""

    point: Literal["target", "delivery", "giver"]
    target_kind: Literal["area", "object"] = "area"
    radius: Distance
    requires_interaction: bool
    target_height: int | float | None = None


class ReachAction(Model):
    """A movement or interaction objective with an authored radius."""

    reach: Reach


class SubmergedInteraction(Model):
    """One timed interaction in the water layer of the mounted target copy."""

    submerged_radius: Distance
    time_limit_seconds: Id


class ProfessionBranch(Model):
    """Authored mapping of a mounted branch column to its admitted profession."""

    column: Name
    profession: Count


class AutomaticLink(Model):
    """Select one observed automatic delivery edge in the mounted quest graph."""

    mission_id: Id
    column: Name


class FallbackReward(Model):
    """Fixed local reward for a mission with no numeric reward reference."""

    experience: Balance
    silver: Balance
    skill_soul: Count | None = None
    items: list[ItemAmount] | None = None
    profession_items: ProfessionItems | None = None
    title_id: Id | None = None


PickupCounts = Annotated[list[Id], Field(min_length=1, max_length=3)] | Literal["cdn"]


class Dependencies(Model):
    """Describe verified catalog routes and explicit links missing from the catalog."""

    open_at_npc: bool = False
    open_at_delivery: bool = False
    story_entry: bool = False
    accept_at_report: MissionId | None = None
    accept_in_arrival: bool = False
    escort: bool = False
    dialogue_event: bool = False
    reviewed_dialogue: bool = False
    report_only_dialogue: bool = False
    personal_level_report: bool = False
    public_transfer: bool = False
    grounded_if_unspecified: bool = False
    letter_portal_id: Id | None = None
    temporary_report: bool = False
    prerequisite_id: MissionId | None = None
    turn_in_trigger: Literal[3, 11] | None = None
    prerequisite_any_of: Annotated[DistinctMissionIds, Field(min_length=1)] | None = None
    excluded_missions: DistinctMissionIds | None = None
    prerequisite_alternatives: Annotated[DistinctMissionIds, Field(min_length=2)] | None = None
    pickup_counts: PickupCounts | None = None
    pickup_action: PickupAction | None = None
    refinement_prerequisite: RefinementPrerequisite | None = None
    client_steps: Annotated[DistinctMissionIds, Field(min_length=1)] | None = None
    battle_admission: BattleAdmission | None = None
    portal_entry: bool = False
    area_action: bool = False
    automatic_from: Annotated[list[AutomaticLink], Field(min_length=1)] | None = None
    choice_prerequisite: MissionId | None = None
    branch: ProfessionBranch | None = None

    @property
    def local_parents(self):
        """Return the local prerequisite IDs when the catalog has no incoming edge."""
        return [self.prerequisite_id] if self.prerequisite_id is not None else self.prerequisite_any_of

    @model_validator(mode="after")
    def consistent_source(self):
        """Keep local prerequisites separate from mounted routes and independent entrances.

        Returns:
            The checked admission declaration.

        Raises:
            ValueError: Competing declarations define how to enter the same mission.
        """
        if self.story_entry and self.model_dump(
            exclude_defaults=True, include=set(Dependencies.model_fields)
        ).keys() - {"story_entry", "open_at_delivery"}:
            raise ValueError("A local story entry requires its own manual report contact")
        if self.temporary_report and not self.letter_portal_id:
            raise ValueError("A temporary report requires a public letter portal")
        if self.battle_admission and (
            self.client_steps != [self.battle_admission.client_mission_id]
            or self.automatic_from
            or self.branch
            or self.local_parents
            or self.open_at_npc
            or self.open_at_delivery
            or self.refinement_prerequisite
        ):
            raise ValueError("An encounter admission requires its exact intermediate client step")
        if self.refinement_prerequisite and (
            self.client_steps != [self.refinement_prerequisite.client_mission_id]
            or self.automatic_from
            or self.branch
            or self.local_parents
            or self.open_at_npc
            or self.open_at_delivery
        ):
            raise ValueError("A refinement prerequisite requires its exact intermediate client step")
        if self.personal_level_report and (
            len(self.automatic_from or ()) != 1
            or self.automatic_from[0].column != "NextMisID0"
            or self.model_dump(exclude_defaults=True, include=set(Dependencies.model_fields)).keys()
            - {"personal_level_report", "automatic_from"}
        ):
            raise ValueError("A personal level report requires one ordinary automatic primary predecessor")
        if self.report_only_dialogue and (
            (
                self.automatic_from is not None
                and (len(self.automatic_from) != 1 or self.automatic_from[0].column != "NextMisID0")
            )
            or self.open_at_npc
            or self.open_at_delivery
            or self.accept_at_report
            or self.accept_in_arrival
            or self.dialogue_event
            or self.reviewed_dialogue
            or self.public_transfer
            or self.local_parents
            or self.turn_in_trigger
            or self.excluded_missions
            or self.prerequisite_alternatives
            or self.pickup_counts
            or self.pickup_action
            or self.client_steps
            or self.portal_entry
            or self.area_action
            or self.choice_prerequisite
            or self.branch
        ):
            raise ValueError("A report-only dialogue requires one ordinary primary predecessor")
        if self.reviewed_dialogue and (
            self.open_at_npc
            or self.open_at_delivery
            or self.dialogue_event
            or self.public_transfer
            or self.local_parents
            or self.prerequisite_alternatives
            or self.automatic_from
            or self.turn_in_trigger
            or self.choice_prerequisite
            or self.client_steps
            or self.branch
        ):
            raise ValueError("A reviewed manual dialogue requires its original direct catalog edge")
        if self.pickup_counts and (len(self.client_steps or []) != 1 or self.branch):
            raise ValueError("A pickup requires a single client step between ordinary missions")
        if self.pickup_action is not None and not self.pickup_counts:
            raise ValueError("A local pickup action requires explicit pickup approval")
        if self.choice_prerequisite is not None and (
            self.local_parents
            or self.prerequisite_alternatives
            or self.automatic_from
            or self.client_steps
            or self.branch
            or self.open_at_npc
            or self.open_at_delivery
            or self.dialogue_event
            or self.public_transfer
            or self.turn_in_trigger
        ):
            raise ValueError("A chosen successor requires only its declared mounted choice prerequisite")
        if (
            self.turn_in_trigger is not None
            and not self.prerequisite_id
            and (
                len(self.automatic_from or ()) != 1
                or self.automatic_from[0].column != "NextMisID0"
                or self.client_steps
                or self.branch
                or self.prerequisite_alternatives
                or self.open_at_npc
                or self.open_at_delivery
            )
        ):
            raise ValueError("A completion trigger requires one local prerequisite or one mounted primary link")
        if self.local_parents and (
            (self.prerequisite_id is not None and self.prerequisite_any_of is not None)
            or self.prerequisite_alternatives
            or self.client_steps
            or self.automatic_from
            or self.branch
            or self.open_at_npc
            or self.open_at_delivery
        ):
            raise ValueError("Choose one local prerequisite without an independent or catalog route")
        return self


class Rule(Dependencies):
    """A checked prerequisite or independent NPC offer with one authored objective."""

    limit_id: Id
    logic_id: Id
    mission_id: MissionId | None = None
    bonus_id: Id | None = None
    action: (
        LootAction
        | ReachAction
        | Copy
        | Immediate
        | Wait
        | SubmergedInteraction
        | Speak
        | ReadMessage
        | Arrival
        | MountRide
        | ReachLevel
        | PaySilver
        | RefineGear
        | ChooseBranch
    )
    client_accept: ClientAccept | None = None
    shared_professions: bool = False
    correct_contact_height: Literal["giver", "delivery", "both"] | None = None
    move_recipient: bool = False
    report_at_area: bool = False
    client_copy: bool = False
    client_action: bool = False
    turn_in_on_interaction: bool = False
    turn_in_on_move: bool = False
    turn_in_on_public_move: bool = False
    turn_in_on_defeat: bool = False
    turn_in_on_return: bool = False
    arrival_report: bool = False
    mounted_target_scene: int | None = None
    entry_source: Literal["catalog", "scene"] = "catalog"
    return_point: Literal["giver", "delivery"] | None = None
    script_id: Id | None = None
    event_id: Id | None = None
    fallback_reward: FallbackReward | None = None
    access: dict[str, int | list[int]] | None = None

    def for_professions(self, available):
        """Expand an explicitly shared trial to the careers on its prerequisite routes.

        Args:
            available: Profession IDs that can reach the trial's parent.

        Returns:
            A rule with the same admission at invitation and entry. Other rules
            retain their authored admission without any changes.

        Raises:
            ValueError: A shared trial has conflicting gates or loses a configured career.
        """
        if not self.shared_professions:
            return self
        if (
            not self.client_accept
            or not isinstance(self.action, Copy)
            or self.branch
            or self.client_accept.allowed_professions != self.action.copy_scene.allowed_professions
            or not available.issuperset(self.client_accept.allowed_professions)
        ):
            raise ValueError("A shared copy requires matching, reachable invitation and entry gates")
        group = {"profession": None, "professions": sorted(available)}
        entry = self.action.copy_scene.model_copy(update=group)
        return self.model_copy(
            update={
                "client_accept": self.client_accept.model_copy(update=group),
                "action": self.action.model_copy(update={"copy_scene": entry}),
            }
        )

    @model_validator(mode="after")
    def consistent_references(self):
        """Check reward references and the return point before loading contacts.

        Returns:
            Rule with one compatible reward selection.

        Raises:
            ValueError: Reward sources conflict or a return requires a missing giver.
        """
        if self.battle_admission and not isinstance(self.action, Copy):
            raise ValueError("Encounter admission requires a private copy")
        if self.access is not None and (
            self.mission_id is None
            or self.automatic_from
            or self.turn_in_trigger
            or self.choice_prerequisite
            or not MissionAccess.parse(self.access, self.mission_id)
        ):
            raise ValueError("Mission access requires an explicit manual offer")
        if self.turn_in_on_return and (
            not isinstance(self.action, Copy)
            or self.event_id is None
            or (self.mission_id is not None and self.event_id != self.mission_id)
            or self.script_id
            or self.client_steps
            or self.automatic_from
            or self.return_point != "giver"
            or self.entry_source != "scene"
            or self.correct_contact_height != "both"
        ):
            raise ValueError("An automatic copy return requires a dedicated self-event at the giver")
        if (self.grounded_if_unspecified or self.letter_portal_id) and (
            not isinstance(self.action, ReachAction)
            or self.action.reach.point != "target"
            or self.action.reach.requires_interaction
            or self.action.reach.target_kind != "area"
            or self.action.reach.target_height is not None
            or len(self.automatic_from or ()) != 1
            or self.automatic_from[0].column != "NextMisID0"
            or self.model_dump(exclude_defaults=True).keys()
            - {
                "mission_id",
                "limit_id",
                "logic_id",
                "bonus_id",
                "action",
                "grounded_if_unspecified",
                "letter_portal_id",
                "temporary_report",
                "correct_contact_height",
                "automatic_from",
                "fallback_reward",
            }
            or self.correct_contact_height is not None
            and not (self.letter_portal_id and self.correct_contact_height == "delivery")
        ):
            raise ValueError("An unspecified ground walk or invitation requires one mounted automatic report route")
        if self.escort:
            allowed = {
                "limit_id",
                "logic_id",
                "bonus_id",
                "mission_id",
                "action",
                "escort",
                "script_id",
                "event_id",
                "access",
            }
            if (
                self.model_fields_set - allowed
                or not self.script_id
                or not self.event_id
                or not isinstance(self.action, ReachAction)
                or self.action.reach.point != "target"
                or self.action.reach.requires_interaction
                or self.action.reach.target_kind != "area"
                or self.action.reach.target_height is not None
            ):
                raise ValueError("A rescue requires its original endpoint, action and public report")
        if self.report_only_dialogue:
            allowed = {
                "limit_id",
                "logic_id",
                "mission_id",
                "bonus_id",
                "fallback_reward",
                "action",
                "automatic_from",
                "report_only_dialogue",
                "correct_contact_height",
                "access",
            }
            if (
                not isinstance(self.action, Speak)
                or self.action.visit_before_speech is not None
                or self.correct_contact_height not in ((None, "delivery") if self.automatic_from else (None, "both"))
                or self.model_dump(exclude_defaults=True).keys() - allowed
            ):
                raise ValueError("A report-only dialogue requires an explicit ordinary NPC report")
        if self.personal_level_report and (
            not isinstance(self.action, ReachLevel)
            or self.model_dump(exclude_defaults=True).keys()
            - {
                "limit_id",
                "logic_id",
                "mission_id",
                "bonus_id",
                "action",
                "personal_level_report",
                "automatic_from",
                "fallback_reward",
            }
        ):
            raise ValueError("A personal level report requires its exact automatic level objective")
        if isinstance(self.action, ReadMessage) or self.turn_in_trigger == 11:
            allowed = {
                "limit_id",
                "logic_id",
                "mission_id",
                "bonus_id",
                "action",
                "prerequisite_id",
                "turn_in_trigger",
                "automatic_from",
            }
            if (
                self.turn_in_trigger != 11
                or not isinstance(self.action, ReadMessage)
                or self.model_dump(exclude_defaults=True).keys() - allowed
            ):
                raise ValueError("A letter requires a verified reading event and exactly one handoff")
        if self.portal_entry:
            allowed = {
                "limit_id",
                "logic_id",
                "mission_id",
                "bonus_id",
                "action",
                "portal_entry",
                "area_action",
                "client_steps",
                "access",
            }
            if (
                not isinstance(self.action, Arrival)
                or self.action.departure_radius is not None
                or self.area_action != bool(self.client_steps)
                or len(self.client_steps or ()) > 1
                or any(name not in allowed for name in self.model_dump(exclude_defaults=True))
            ):
                raise ValueError(
                    "A portal requires an explicit arrival and one optional area step without special admission"
                )
        elif self.area_action:
            raise ValueError("An area action requires a portal entry")
        if self.choice_prerequisite is not None and (
            not isinstance(self.action, Speak)
            or self.client_accept
            or self.client_action
            or self.client_copy
            or self.move_recipient
            or self.action.visit_before_speech is not None
        ):
            raise ValueError("A chosen successor must be one ordinary automatic speech")
        if isinstance(self.action, ChooseBranch) and (
            self.open_at_npc
            or self.open_at_delivery
            or self.local_parents
            or self.prerequisite_alternatives
            or self.automatic_from
            or self.choice_prerequisite
            or self.client_steps
            or self.branch
            or self.client_accept
            or self.client_action
            or self.client_copy
            or self.move_recipient
            or self.turn_in_on_interaction
            or self.script_id
            or self.event_id
        ):
            raise ValueError("A choice requires a manual mounted dialogue and its ordinary predecessor")
        if self.return_point == "giver" and (self.client_accept or self.automatic_from or self.turn_in_trigger):
            raise ValueError("A giverless mission cannot return to its giver")
        if self.bonus_id is not None and self.fallback_reward is not None:
            raise ValueError("bonus_id cannot be combined with fallback_reward")
        return self


SERVER_ACTION_TYPES = {
    LootAction: ((2, 2), (2, 6)),
    ReachAction: ((2, 3), (2, 5), (2, 7), (2, 12), (4, 5)),
    Copy: ((2, 7),),
    Arrival: ((2, 7),),
    Immediate: ((2, 3), (4, 3)),
    Wait: ((2, 12), (4, 12)),
    Speak: ((2, 3), (3, 3), (4, 3)),
    ChooseBranch: ((4, 20),),
    MountRide: ((2, 7),),
    ReachLevel: ((2, 8),),
    RefineGear: ((2, 12), (2, 13)),
    PaySilver: ((2, 16), (3, 16), (4, 16), (5, 16)),
}
CATALOG_TURN_IN_DIALOGUE_TYPES = ((3, 3), (5, 3))


def read_mission_rules(path):
    """Read authored rules and check selectors across the entire selection.

    Args:
        path: A local path or list of local paths in document order.

    Returns:
        Validated rules indexed by limit ID or explicit (limit ID, mission ID).

    Raises:
        ValueError: A file is invalid or selectors overlap or repeat.
    """
    adapter = TypeAdapter(Annotated[list[Rule], Field(min_length=1)])
    rules_by_selector, sources, explicit_missions, explicit_limits = {}, {}, {}, {}
    for source, entries in mission_documents(path, section="rules"):
        try:
            rules = adapter.validate_python(entries)
        except ValidationError as error:
            raise ValueError(f"{source}: {error}") from error
        for rule in rules:
            limit = rule.limit_id
            if rule.mission_id is None:
                if limit in rules_by_selector:
                    raise ValueError(
                        f"{source}: Duplicate authored mission limit {limit} (already in {sources[limit]})"
                    )
                if limit in explicit_limits:
                    raise ValueError(
                        f"{source}: Overlapping authored mission limit {limit} (already in {explicit_limits[limit]})"
                    )
                selector = limit
            else:
                if rule.mission_id in explicit_missions:
                    raise ValueError(
                        f"{source}: Duplicate authored mission selector {rule.mission_id} "
                        f"(already in {explicit_missions[rule.mission_id]})"
                    )
                if limit in rules_by_selector:
                    raise ValueError(
                        f"{source}: Overlapping authored mission limit {limit} (already in {sources[limit]})"
                    )
                selector = (limit, rule.mission_id)
                explicit_missions[rule.mission_id] = source
                explicit_limits.setdefault(limit, source)
            rules_by_selector[selector] = rule
            sources[selector] = source
    return rules_by_selector


def select_mission_rules(rows, rules, configured=()):
    """Bind uniform limits and explicit selectors to exactly their source rows.

    Args:
        rows: Numeric source references indexed by mission ID.
        rules: Validated authored rules indexed by their selectors.
        configured: Mission IDs already included in the resolved profile.

    Returns:
        Selected authored rules indexed by mission ID in catalog order.

    Raises:
        ValueError: A selector is missing, ambiguous, overlapping or incompatible.
    """
    by_limit = {key: rule for key, rule in rules.items() if rule.mission_id is None}
    selected = {key: by_limit[int(row["LimitID"])] for key, row in rows.items() if int(row["LimitID"]) in by_limit}
    existing = set(configured)
    if (
        len(selected) != len(by_limit)
        or {rule.limit_id for rule in selected.values()} != by_limit.keys()
        or selected.keys() & existing
    ):
        matches = {}
        for key, rule in selected.items():
            matches.setdefault(rule.limit_id, []).append(key)
        ambiguous = {limit: sorted(keys) for limit, keys in sorted(matches.items()) if len(keys) > 1}
        raise ValueError(
            f"Missing or ambiguous authored mission rule: missing limits {sorted(by_limit.keys() - matches.keys())}; "
            f"ambiguous limits {ambiguous}; already configured missions {sorted(selected.keys() & existing)}"
        )
    for rule in rules.values():
        key = rule.mission_id
        if key is None:
            continue
        row = rows.get(key)
        if row is None:
            raise ValueError(f"Missing authored mission selector {key}")
        if int(row["LimitID"]) != rule.limit_id or int(row["LogicID0"]) != rule.logic_id:
            raise ValueError(f"Incompatible limit or logic reference for authored mission selector {key}")
        if key in selected or rule.limit_id in by_limit:
            raise ValueError(f"Overlapping authored mission selector {key}")
        if key in existing:
            raise ValueError(f"Already configured mission selector {key}")
        selected[key] = rule
    for key, rule in selected.items():
        actual = rows[key].get("BonusID")
        if rule.bonus_id is not None and (actual is None or int(actual) != rule.bonus_id):
            raise ValueError(f"Incompatible bonus reference for authored mission {key}: expected {rule.bonus_id}")
    return {key: selected[key] for key in rows if key in selected}


def travels_with_reporter(pair, fields):
    """Recognize a manual dialogue carried by the same actor between two maps.

    Args:
        pair: Mounted mission and logic types.
        fields: Numeric flags, trigger and mounted contact fields.

    Returns:
        Whether the report and destination identify a single eligible escort.
    """
    return (
        pair == (3, 3)
        and fields["AutoAcceptTrigerType"] in ("0", "1")
        and all(
            int(fields[name]) == 0 for name in ("AutoAccept", "AutoComit", "AceptIsFly", "ComitIsFly", "TarPosIsFly0")
        )
        and all(int(fields[name]) <= 0 for name in ("ScriptID", "EventTriggerID", "LogicID1", "LogicID2"))
        and int(fields["AceptNpcDataID"]) > 0
        and fields["AceptNpcDataID"] == fields["ComitNpcDataID"] == fields["TarNpcDataID0"]
        and fields["AceptNpcSceneID"] != fields["ComitNpcSceneID"] == fields["TarNpcSceneID0"]
        and min(int(fields[name]) for name in ("AceptNpcSceneID", "ComitNpcSceneID")) > 0
        and all(float(fields["ComitPos" + axis]) == float(fields[f"TarPos{axis}0"]) for axis in "XZ")
    )


def reports_at_target(placement):
    """Recognize a local search with no separate delivery position or actor.

    Args:
        placement: Numeric contact fields from the mounted mission dictionary.

    Returns:
        Whether a manual side search can use its destination as the report area.
    """
    point = [float(placement[f"TarPos{axis}0"]) for axis in "XYZ"]
    return (
        int(placement["AceptNpcDataID"]) > 0
        and int(placement["AceptNpcSceneID"]) > 0
        and placement["TarNpcSceneID0"] == placement["AceptNpcSceneID"]
        and int(placement["TarNpcDataID0"]) == -1
        and all(
            float(placement[f"Comit{field}"]) == -1 for field in ("NpcDataID", "NpcSceneID", "PosX", "PosY", "PosZ")
        )
        and all(math.isfinite(value) and value != -1 for value in point)
        and any(point)
    )


def public_walk_shape(pair, fields):
    """Recognize a manual, automatic movement report in the giver's own map.

    Args:
        pair: Mounted mission and logic types.
        fields: Numeric flags, trigger and mounted contacts.

    Returns:
        Whether the mission has one local area and no extra action.
    """
    return (
        pair == (2, 5)
        and fields["AutoAcceptTrigerType"] == "1"
        and fields["AutoAccept"] == "0"
        and fields["AutoComit"] == "1"
        and all(int(fields[name]) == 0 for name in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"))
        and all(int(fields[name]) <= 0 for name in ("ScriptID", "EventTriggerID", "LogicID1", "LogicID2"))
        and reports_at_target(fields)
    )


def public_walk_point(key, scene, point, radius):
    """Resolve the actual surface near the mounted movement objective.

    Args:
        key: Quest ID used in diagnostics.
        scene: Loaded public scene with navigation data.
        point: Mounted target coordinates.
        radius: Mounted objective radius.

    Returns:
        A verified dry or water-surface waypoint.

    Raises:
        ValueError: The target is ambiguous, underwater or unsupported.
    """
    ground = scene.ground
    if not scene.require_ground_contact or not ground or scene.arrival_only or not scene.supports_public_return:
        raise ValueError(f"Unverified public movement map for mission {key}")
    x, y, z = point
    surfaces = {top for _, top in ground.water_layers(x, z) if abs(top - y) <= min(radius, ground.step)}
    if surfaces:
        if len(surfaces) != 1 or not scene.allow_pole_swim:
            raise ValueError(f"Ambiguous or disabled water surface for mission {key}")
        target = (x, surfaces.pop(), z)
        if scene.accepts_move(target, target):
            return list(target)
        raise ValueError(f"Unsupported water surface for mission {key}")
    if ground.in_water(point):
        raise ValueError(f"Submerged movement objective for mission {key}")
    return grounded_objective(key, scene.class_id, point, ground)


@dataclass(frozen=True)
class MissionTables:
    """Hold one compiler pass's validated links, references, placements, triggers and actors."""

    catalog: dict
    rows: dict
    details: dict
    actors: dict
    dialogue_events: frozenset[int] = frozenset()
    defeats: tuple | None = None
    choices: dict | None = None
    completion_dialogues: frozenset[int] = frozenset()
    story_entries: frozenset[int] = frozenset()
    reviewed_dialogues: frozenset[int] = frozenset()
    letters: frozenset[int] = frozenset()
    escorts: dict | None = None
    report_only_dialogues: frozenset[int] = frozenset()
    personal_levels: dict | None = None


def bind_letter(key, rule, row, parents, resolved, scenes, rewards):
    """Deliver one dialogue at a completed public report without claiming its reward.

    Args:
        key: Verified letter identifier.
        rule: Authored reading objective with a single local or mounted gate.
        row: Mounted references for the letter.
        parents: Resolved handoff IDs.
        resolved: Earlier mission profiles.
        scenes: Available gameplay scenes.
        rewards: Local prices indexed by the mounted reward reference.

    Returns:
        A quest for the ordinary mission state and reward transaction.

    Raises:
        ValueError: The parent is unavailable, private or already owns a follow-up.
    """
    parent = resolved.get(parents[0]) if len(parents) == 1 else None
    if (
        not parent
        or rule.mission_id != key
        or "auto_accept_next" in parent
        or not (parent.get("turn_in_npc") or {}).get("data_id")
        or parent.get("enter_scene_on_turn_in")
        or parent.get("arrival_report")
        or not (scene := scenes.get(parent["scene_class"]))
        or not scene.supports_public_return
        or not scene.require_ground_contact
    ):
        raise ValueError(f"A letter requires one available public report for mission {key}")
    return dict(
        mission_id=key,
        scene_class=parent["scene_class"],
        prerequisite_any_of=parents,
        npc=None,
        action={"read_message": True},
        can_abandon=False,
        **fixed_reward(rewards, row, key),
    )


def bind_letter_portal(key, portal_id, letter_id, city, resolved, scenes):
    """Anchor a one-way public invitation to the previous report and destination spawn.

    Args:
        key: Automatically assigned walk in the receiving city.
        portal_id: Local route ID configured by the operator.
        letter_id: Sole confirmed predecessor of the walk.
        city: Catalog scene of the destination contact and walk objective.
        resolved: Earlier missions in dependency order.
        scenes: Mutable scene registry being built for this profile.

    Raises:
        ValueError: The route cannot be anchored to two verified public surfaces.
    """
    letter = resolved[letter_id]
    previous = letter.get("prerequisite_any_of") or ()
    report = resolved.get(previous[0]) if len(previous) == 1 else None
    source = scenes.get(letter["scene_class"])
    destination = scenes.get(city)
    if (
        letter.get("action") != {"read_message": True}
        or not report
        or not (contact := report.get("turn_in_npc"))
        or not contact.get("data_id")
        or report["scene_class"] != letter["scene_class"]
        or contact.get("scene_class", letter["scene_class"]) != letter["scene_class"]
        or city == letter["scene_class"]
        or any(
            not scene or not scene.supports_public_return or not scene.require_ground_contact or not scene.ground
            for scene in (source, destination)
        )
        or not source.accepts_entry_position(contact["position"], source.ground_profile)
        or not destination.accepts_entry_position(destination.spawn, destination.ground_profile)
    ):
        raise ValueError(f"Unverified public invitation for mission {key}")
    portal = dict(
        portal_id=portal_id,
        mission_id=key,
        source=contact["position"],
        radius=contact["radius"],
        destination_scene=city,
        destination=list(destination.spawn),
    )
    scenes[source.class_id] = replace(source, mission_portal=(*source.mission_portals, portal))


def bind_personal_level(key, rule, row, parents, resolved, scenes, rewards):
    """Bind a verified automatic level report to its existing public predecessor.

    Args:
        key: Verified mission ID.
        rule: Authored level objective and automatic edge.
        row: Mounted reward reference.
        parents: Resolved prerequisite IDs.
        resolved: Earlier mission profiles.
        scenes: Available gameplay scenes.
        rewards: Local fixed reward amounts.

    Returns:
        A personal claim tied to the earned automatic prerequisite.

    Raises:
        ValueError: The source, reward or public predecessor is incompatible.
    """
    parent = resolved.get(parents[0]) if len(parents) == 1 else None
    if (
        parent is None
        or rule.mission_id != key
        or rule.automatic_from[0].mission_id != parents[0]
        or parent.get("auto_accept_next")
        or parent.get("enter_scene_on_turn_in")
        or parent.get("arrival_report")
        or parent.get("action", {}).get("arrival_scene")
        or not (scene := scenes.get(parent["scene_class"]))
        or not scene.supports_public_return
        or scene.arrival_only
        or not scene.require_ground_contact
    ):
        raise ValueError(f"A personal level report requires one available public predecessor for mission {key}")
    if rule.fallback_reward is not None:
        if int(row["BonusID"]) > 0:
            raise ValueError(f"Fallback reward conflicts with bonus reference for mission {key}")
        reward = rule.fallback_reward.model_dump(exclude_none=True)
    else:
        reward = fixed_reward(rewards, row, key)
    if reward["experience"]:
        raise ValueError(f"A personal level milestone cannot issue experience for mission {key}")
    return dict(
        mission_id=key,
        scene_class=parent["scene_class"],
        prerequisite_any_of=parents,
        npc=None,
        action={"reach_level": rule.action.reach_level},
        personal_level_report=True,
        can_abandon=False,
        **reward,
    )


def bind_escort(key, rule, route, evidence, resolved, scenes, placement, actors):
    """Keep the timed rescue and endpoint private until an explicit public report.

    Args:
        key: Approved report ID.
        rule: Authored movement radius and mounted script references.
        route: Ordered survey and client action IDs.
        evidence: Verified action, endpoint and public actor metadata.
        resolved: Already bound missions in prerequisite order.
        scenes: Available copies and public scenes, updated for a missing actor.
        placement: Numeric target and contact fields.
        actors: Mounted public actor attributes.

    Returns:
        A private walking objective with one timed area and a public recipient.

    Raises:
        ValueError: A prior walk, instance, script or actor has changed.
    """
    parent, step = route
    if not evidence or rule.mission_id != key or (evidence["parent_id"], evidence["client_mission_id"]) != route:
        raise ValueError(f"Missing verified rescue for mission {key}")
    prior = resolved.get(evidence["previous_id"], {})
    survey = resolved[parent]
    copy = evidence["scene_class"]
    city = evidence["public_scene_class"]
    private, public = scenes.get(copy), scenes.get(city)
    if (
        not private
        or not private.arrival_only
        or private.exit_to != city
        or not private.require_ground_contact
        or not public
        or not public.supports_public_return
        or not public.require_ground_contact
        or prior.get("auto_accept_next") != parent
        or survey.get("auto_accept_next")
        or not prior.get("turn_in_on_move")
        or not survey.get("turn_in_on_move")
        or prior.get("scene_class") != copy
        or survey.get("scene_class") != copy
        or prior["action"].get("position") != evidence["previous_position"]
        or survey["action"].get("position") != evidence["parent_position"]
        or rule.script_id != evidence["script_id"]
        or rule.event_id != evidence["event_id"]
        or rule.logic_id != evidence["endpoint"]["logic_id"]
        or int(placement["ComitNpcDataID"]) != evidence["delivery"]["npc_data_id"]
        or [float(placement["ComitPos" + axis]) for axis in "XYZ"] != evidence["delivery"]["position"]
    ):
        raise ValueError(f"Incompatible private survey or public delivery for rescue {key}")
    delivery = contact(key, placement, city, "Comit", scenes, actors, correct_height=True)
    area = {name: evidence["action"][name] for name in ("position", "radius", "seconds")}
    return dict(
        mission_id=key,
        scene_class=copy,
        prerequisite_any_of=[parent],
        npc=None,
        action=dict(position=evidence["endpoint"]["position"], radius=rule.action.reach.radius),
        arrival_report=True,
        accept_in_arrival=True,
        can_abandon=False,
        turn_in_npc=delivery | {"scene_class": city},
        area_prerequisite=dict(area_mission_id=step, scene_class=copy, areas=[area]),
    )


def handoff_scene(previous, scenes):
    """Resolve the scene at which a completed mission releases its successor.

    Args:
        previous: Resolved prerequisite definition.
        scenes: Configured public and private maps.

    Returns:
        The actual report scene, confirmed arrival, or original mission scene.

    Raises:
        ValueError: A remote report cannot be reached through its private exit.
    """
    source = previous["scene_class"]
    if previous.get("arrival_report"):
        report = previous["turn_in_npc"].get("scene_class", source)
        if report != source:
            if (
                source not in scenes
                or not scenes[source].arrival_only
                or scenes[source].exit_to != report
                or report not in scenes
                or not scenes[report].supports_public_return
            ):
                raise ValueError("Invalid public report after a private journey")
            return report
    return previous.get("action", {}).get("arrival_scene", source)


def load_continuations(root, by_limit, rewards, quests, scenes, *, tables=None):
    """Resolve authored objectives and register their required contacts.

    Args:
        root: Mounted catalog root.
        by_limit: Validated continuation rules indexed by limit or explicit selector.
        rewards: Local fixed rewards indexed by bonus reference.
        quests: Previously resolved quest profiles in prerequisite order.
        scenes: All registered maps, including selected mission copies.
        tables: Preloaded numeric data for repeated validation of one mounted snapshot.

    Returns:
        Additional quest profiles in prerequisite order.

    Raises:
        ValueError: A rule, route, target or reward is missing or ambiguous.
    """
    catalog = tables.catalog if tables else read_mission_links(root)
    rows = tables.rows if tables else read_mission_server_rows(root)
    resolved = {quest["mission_id"]: quest for quest in quests}
    selected = select_mission_rules(rows, by_limit, resolved)
    level_ids = {key for key, rule in selected.items() if rule.personal_level_report}
    if level_ids:
        levels = (
            tables.personal_levels
            if tables and tables.personal_levels is not None
            else {
                key: entry["raw_level"]
                for key, entry in read_personal_level_sources(root, level_ids, catalog=catalog).items()
                if entry["reason"] is None
            }
        )
        if any(levels.get(key) != selected[key].action.reach_level for key in level_ids):
            raise ValueError("Unverified personal level report threshold")
    letters = {k for k, r in selected.items() if isinstance(r.action, ReadMessage)}
    if letters:
        verified = (
            tables.letters
            if tables
            else {k for k, v in read_letter_sources(root, letters, catalog=catalog).items() if v["reason"] is None}
        )
        if letters - verified:
            raise ValueError(f"Unverified quest letters {sorted(letters - verified)}")
    active_followups = {key: row["auto_accept_next"] for key, row in resolved.items() if row.get("auto_accept_next")}
    incoming = authored_predecessors(catalog, selected, resolved.keys(), active_followups=active_followups)
    escorts = escort_routes(catalog, {key for key, rule in selected.items() if rule.escort})
    rescue_sources = (
        tables.escorts
        if tables and tables.escorts is not None
        else load_escort_prerequisites(root, escorts, catalog=catalog)
    )
    portals = {key: rule for key, rule in selected.items() if rule.portal_entry}
    portal_parents = predecessor_links(catalog, set(portals)) if portals else {}
    for key, rule in portals.items():
        parents = incoming[key]
        if rule.mission_id != key or len(parents) != 1:
            raise ValueError(f"Missing active portal prerequisite for mission {key}")
        parent = parents[0]
        if (
            catalog[parent][0]
            or parent in active_followups
            or (
                not rule.client_steps
                and (catalog[parent][1] != {"NextMisID0": key} or portal_parents[key] != {parent: ["NextMisID0"]})
            )
        ):
            raise ValueError(f"Incompatible mounted portal predecessor for mission {key}")
    area_prerequisites = (
        load_area_prerequisites(
            root,
            {key: (incoming[key][0], rule.client_steps[0]) for key, rule in portals.items() if rule.client_steps},
            catalog=catalog,
        )
        if portals
        else {}
    )
    open_keys = {
        key
        for key, rule in selected.items()
        if isinstance(rule.action, LootAction) and rule.action.loot.open_defeat_type
    }
    defeat_rows = tables.defeats if tables else None
    if open_keys and defeat_rows is None:
        defeat_rows = defeat_catalog(root, open_keys, links=catalog)
    choice_ids = {key for key, rule in selected.items() if isinstance(rule.action, ChooseBranch)}
    automatic_ids = {
        key for key, rule in selected.items() if rule.automatic_from or rule.turn_in_trigger or rule.choice_prerequisite
    }
    manual_ids = {
        key
        for key, rule in selected.items()
        if (
            rule.open_at_delivery
            or rule.accept_at_report
            or rule.accept_in_arrival
            or rule.public_transfer
            or rule.turn_in_on_public_move
            or (rule.report_at_area and catalog[key][2] == (4, 5))
        )
    }
    trials = {key: rule.client_steps for key, rule in selected.items() if rule.branch and rule.client_steps}
    trial_steps = {step for steps in trials.values() for step in steps}
    report_battles = {
        key: rule.client_steps[0]
        for key, rule in selected.items()
        if isinstance(rule.action, Copy) and rule.client_steps and not rule.branch
    }
    workshops = {key for key, rule in selected.items() if isinstance(rule.action, RefineGear)}
    workshop_steps = {step for key in workshops for step in (selected[key].client_steps or ())}
    dialogue_ids = {key for key, rule in selected.items() if rule.dialogue_event}
    reviewed_ids = {key for key, rule in selected.items() if rule.reviewed_dialogue}
    report_only_ids = {key for key, rule in selected.items() if rule.report_only_dialogue}
    walk_report_ids = {
        key
        for key, rule in selected.items()
        if isinstance(rule.action, ReachAction) and catalog[key][2] in PUBLIC_REPORT_WALK_TYPES
    }
    collection_steps = {key: rule.client_steps[0] for key, rule in selected.items() if rule.pickup_counts}
    departures = {key for key in collection_steps if isinstance(selected[key].action, Arrival)}
    triggered = (
        automatic_ids
        | departures
        | choice_ids
        | manual_ids
        | trial_steps
        | trials.keys()
        | report_battles.keys()
        | set(report_battles.values())
        | dialogue_ids
        | reviewed_ids
        | report_only_ids
        | walk_report_ids
        | workshops
        | workshop_steps
    )
    triggers = (
        tables.details
        if tables
        else (localized_rows(root, "MisBase", triggered, ("AutoAcceptTrigerType",)) if triggered else {})
    )
    for key in automatic_ids:
        if triggers[key]["AutoAcceptTrigerType"] != str(selected[key].turn_in_trigger or 1):
            raise ValueError(f"Unsupported automatic trigger for mission {key}")
    pickups = (
        load_pickup_prerequisites(
            root,
            {step: selected[key].pickup_counts for key, step in collection_steps.items()},
            predecessors={
                step: incoming[key][0]
                for key, step in collection_steps.items()
                if key in departures and len(incoming[key]) == 1
            },
            actions={
                step: selected[key].pickup_action
                for key, step in collection_steps.items()
                if selected[key].pickup_action
            },
        )
        if collection_steps
        else {}
    )
    speech_steps = {
        key: rule.client_steps[0]
        for key, rule in selected.items()
        if isinstance(rule.action, Speak)
        and rule.automatic_from is not None
        and not rule.pickup_counts
        and rule.client_steps is not None
        and len(rule.client_steps) == 1
    }
    for key, step in speech_steps.items():
        row = rows[step]
        if (
            catalog[step][2] != (4, 14)
            or int(row["AutoAccept"]) != 0
            or int(row["AutoComit"]) != 0
            or any(int(row[field]) > 0 for field in ("ScriptID", "EventTriggerID", "LogicID1", "LogicID2"))
        ):
            raise ValueError(f"Incompatible automatic client step for mission {key}")
    step_ids = set(speech_steps.values()) | trial_steps | workshop_steps | set(pickups) | set(report_battles.values())
    if tables:
        speech_step_placements = {key: tables.details[key] for key in step_ids}
        placements = {key: tables.details[key] for key in selected}
    else:
        speech_step_placements = read_mission_contacts(root, step_ids) if step_ids else {}
        placements = read_mission_contacts(root, selected.keys())
    if choice_ids:
        choice_fields = {key: rows[key] | placements[key] | triggers[key] for key in triggered if key in placements}
        verified_choices = (
            tables.choices
            if tables and tables.choices is not None
            else mounted_choice_routes(root, catalog, choice_fields, choice_ids)
        )
        if any(verified_choices.get(key) != selected[key].action.choose_branch.successors for key in choice_ids):
            raise ValueError("A branch choice requires its exact mounted menu and both stationary automatic options")
    if report_battles:
        predecessors = read_mission_contacts(root, {incoming[key][0] for key in report_battles})
        for key, step in report_battles.items():
            parent = incoming[key][0]
            rule = selected[key]
            if (
                len(rule.client_steps) != 1
                or not rule.battle_admission
                or rule.automatic_from
                or rule.entry_source != "scene"
                or rule.return_point != "giver"
                or rule.correct_contact_height != "both"
                or rule.action.copy_scene.events
                or len(rule.action.copy_scene.defeat_targets or ()) != 1
            ):
                raise ValueError(f"Unverified encounter report for mission {key}")
            gate = selected[parent].access if parent in selected else resolved[parent].get("access")
            verify_battle_admission(parent, step, rows, gate, rule)
            placements[key] = report_battle_contact(
                catalog,
                parent,
                step,
                key,
                predecessors[parent],
                rows[step] | speech_step_placements[step] | triggers[step],
                rows[key] | placements[key] | triggers[key],
            )
    for key in trials:
        placements[key] = training_contacts(
            key, selected[key], rows, speech_step_placements | {key: placements[key]}, triggers
        )
    for key in workshops:
        placements[key] = workshop_contact(
            key, selected[key], catalog, rows, speech_step_placements | {key: placements[key]}, triggers
        )
    walk_reports = verify_public_walk_reports(
        root,
        catalog,
        {key: rows[key] | placements[key] | triggers[key] for key in walk_report_ids},
        grounded_if_unspecified={key for key, rule in selected.items() if rule.grounded_if_unspecified},
    )
    event_fields = {key: rows[key] | placements[key] | triggers[key] for key in dialogue_ids}
    dialogue_shapes = {
        key for key in dialogue_ids if dialogue_event_npcs(key, catalog[key], event_fields[key]) is not None
    }
    if tables:
        dialogue_events = dialogue_shapes & tables.dialogue_events
    else:
        dialogue_events = mounted_dialogue_events(root, catalog, event_fields, dialogue_ids)
    reviewed_fields = {key: rows[key] | placements[key] | triggers[key] for key in reviewed_ids}
    if tables:
        verified_reviewed = {
            key
            for key in reviewed_ids
            if key in tables.reviewed_dialogues
            and reviewed_dialogue_npcs(catalog[key], reviewed_fields[key]) is not None
        }
    else:
        verified_reviewed = reviewed_ids - review_manual_dialogues(root, catalog, reviewed_fields, reviewed_ids).keys()
    report_only_fields = {key: rows[key] | placements[key] | triggers[key] for key in report_only_ids}
    if tables:
        verified_reports = {
            key
            for key in report_only_ids
            if key in tables.report_only_dialogues
            and report_only_dialogue_npc(catalog[key], report_only_fields[key]) is not None
        }
    else:
        verified_reports = (
            report_only_ids - review_report_only_dialogues(root, catalog, report_only_fields, report_only_ids).keys()
        )
    report_only_links = predecessor_links(catalog, report_only_ids)
    manual_report_contacts = manual_report_client_contacts(
        root, report_only_fields, {key for key in verified_reports if not selected[key].automatic_from}
    )
    story_ids = {key for key, rule in selected.items() if rule.story_entry}
    story_fields = {key: rows[key] | placements[key] | triggers[key] for key in story_ids}
    verified_story = (
        story_ids & tables.story_entries
        if tables
        else story_ids - review_story_entries(root, catalog, story_fields, story_ids).keys()
    )
    linked_completions = {
        key: rule.automatic_from[0].mission_id
        for key, rule in selected.items()
        if rule.turn_in_trigger == 3 and rule.automatic_from
    }
    if tables:
        verified_completions = linked_completions.keys() & tables.completion_dialogues
    else:
        completion_fields = {key: rows[key] | placements[key] | triggers[key] for key in linked_completions}
        verified_completions = (
            linked_completions.keys()
            - review_catalog_turn_in_dialogues(root, catalog, completion_fields, linked_completions).keys()
        )
    contacts = {
        int(row[prefix + "NpcDataID"])
        for row in placements.values()
        for prefix in ("Acept", "Comit")
        if int(row[prefix + "NpcDataID"]) > 0
    }
    contacts.update(
        int(row["AceptNpcDataID"]) for row in speech_step_placements.values() if int(row["AceptNpcDataID"]) > 0
    )
    contacts.update(
        int(placements[key]["TarNpcDataID0"])
        for key, rule in selected.items()
        if isinstance(rule.action, LootAction) and int(placements[key]["TarNpcDataID0"]) > 0
    )
    object_targets = {
        key: int(placements[key]["TarNpcDataID0"])
        for key, rule in selected.items()
        if isinstance(rule.action, ReachAction) and rule.action.reach.target_kind == "object"
    }
    contacts.update(target for target in object_targets.values() if target > 0)
    if tables:
        actors = tables.actors
        if not actors.keys() >= contacts:
            raise ValueError(f"Missing NPC attributes for {sorted(contacts - actors.keys())}")
    else:
        actors = localized_rows(root, "NpcAttr", contacts, ("Level", "ForceId", "DialogRadius")) if contacts else {}
    reachable = {}
    for quest in quests:
        parents = quest.get("prerequisite_any_of") or (
            [quest["prerequisite_id"]] if quest.get("prerequisite_id") else []
        )
        reachable[quest["mission_id"]] = set(quest.get("start_professions", ())) | set().union(
            *(reachable[parent] for parent in parents)
        )
    additions = []
    for key in TopologicalSorter(incoming).static_order():
        if key in resolved:
            continue
        if key not in selected or (
            not incoming[key] and not (selected[key].open_at_npc or selected[key].open_at_delivery)
        ):
            raise ValueError(f"Missing prerequisite route for mission rule {key}")
        rule, row, placement = selected[key], rows[key], placements[key]
        parents = sorted(incoming[key])
        professions = set().union(*(reachable[parent] for parent in parents))
        if key in escorts or key in letters or key in level_ids:
            if key in escorts:
                mission = bind_escort(
                    key, rule, escorts[key], rescue_sources.get(key), resolved, scenes, placement, actors
                )
                mission.update(fixed_reward(rewards, row, key))
            else:
                mission = (bind_personal_level if key in level_ids else bind_letter)(
                    key, rule, row, parents, resolved, scenes, rewards
                )
                resolved[parents[0]]["auto_accept_next"] = key
            resolved[key] = mission
            reachable[key] = professions
            additions.append(mission)
            continue
        rule = rule.for_professions(professions)
        if isinstance(rule.action, SubmergedInteraction):
            rule = bind_underwater_copy(key, rule, placement, scenes, professions)
        side_job = catalog[key][2][0] == 4
        if rule.open_at_npc and (incoming[key] or rule.mission_id is None or not side_job):
            raise ValueError(f"Independent NPC mission {key} requires an explicit, unlinked side job")
        if rule.open_at_delivery and (
            rule.open_at_npc
            or incoming[key]
            or rule.mission_id is None
            or catalog[key][2] != ((2, 3) if rule.story_entry else (4, 3))
            or not isinstance(rule.action, Speak)
            or any(int(placement[field]) > 0 for field in ("AceptNpcSceneID", "AceptNpcDataID"))
            or any(float(placement[f"AceptPos{axis}"]) != -1 for axis in "XYZ")
            or triggers[key]["AutoAcceptTrigerType"] not in ("0", "1")
            or int(row["EventTriggerID"]) > 0
            or int(row["ScriptID"]) > 0
            or int(row["AutoAccept"]) != 0
            or int(row["AutoComit"]) != int(rule.story_entry)
        ):
            raise ValueError(f"Independent delivery mission {key} requires an explicit ordinary dialogue side job")
        if rule.story_entry and (
            not rule.open_at_delivery
            or key not in verified_story
            or not story_entry_npc(catalog[key][2], story_fields[key])
            or not story_entry_access(key, rule.access, resolved.keys() | selected.keys())
        ):
            raise ValueError(f"Unverified local story entry for mission {key}")
        supported_types = ((2, 13),) if key in trials else SERVER_ACTION_TYPES[type(rule.action)]
        if key in report_battles:
            supported_types = ((2, 3),)
        extended_walk = (
            key in walk_reports
            and parents
            and isinstance(rule.action, ReachAction)
            and rule.action.reach.point == "target"
            and not rule.action.reach.requires_interaction
            and rule.action.reach.target_kind == "area"
            and not (
                rule.open_at_npc
                or rule.open_at_delivery
                or rule.move_recipient
                or rule.client_action
                or rule.client_accept
                or rule.client_copy
                or rule.branch
                or rule.portal_entry
                or rule.public_transfer
                or rule.accept_in_arrival
                or rule.arrival_report
                or rule.report_at_area
                or rule.turn_in_on_defeat
                or rule.turn_in_on_move
                or rule.turn_in_on_public_move
                or rule.turn_in_on_interaction
                or rule.script_id
                or rule.event_id
            )
        )
        if extended_walk:
            supported_types = (*supported_types, catalog[key][2])
        if gate := rule.refinement_prerequisite:
            if (
                len(parents) != 1
                or rule.client_steps != [gate.client_mission_id]
                or catalog[gate.client_mission_id] != (True, {"NextMisID0": key}, (2, 13))
                or resolved[parents[0]].get("action", {}).get("refine_gear", {}).get("level", gate.level) >= gate.level
            ):
                raise ValueError(f"Unverified intermediate refinement for mission {key}")
            parent, step = parents[0], gate.client_mission_id
            step_fields = rows[step]
            trigger = localized_rows(root, "MisBase", {step}, ("AutoAcceptTrigerType",))[step]
            positions = read_mission_contacts(root, {parent, step})
            if (
                step_fields["AutoAccept"] != "0"
                or step_fields["AutoComit"] != "0"
                or trigger["AutoAcceptTrigerType"] not in ("0", "1")
                or any(int(step_fields[name]) > 0 for name in ("ScriptID", "EventTriggerID", "LogicID1", "LogicID2"))
                or any(positions[step][name] != positions[parent][name] for name in positions[step])
                or any(int(positions[step][name]) != 0 for name in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"))
            ):
                raise ValueError(f"Unverified client refinement source for mission {key}")
        if (rule.grounded_if_unspecified or rule.letter_portal_id) and (
            not extended_walk
            or len(parents) != 1
            or rule.automatic_from[0].mission_id != parents[0]
            or resolved[parents[0]].get("action") != {"read_message": True}
        ):
            raise ValueError(f"Unverified grounded letter walk for mission {key}")
        if rule.portal_entry:
            supported_types = ((3, 7),)
        if rule.report_only_dialogue:
            if (
                rule.mission_id != key
                or key not in verified_reports
                or (not rule.automatic_from and (rule.access is None or "min_level" not in rule.access))
                or len(parents) != 1
                or catalog[parents[0]][0]
                or catalog[parents[0]][1] != {"NextMisID0": key}
                or report_only_links[key] != {parents[0]: ["NextMisID0"]}
            ):
                raise ValueError(f"Unverified report-only dialogue for mission {key}")
            supported_types = REPORT_ONLY_DIALOGUE_TYPES
        if rule.reviewed_dialogue:
            if (
                rule.mission_id != key
                or key not in verified_reviewed
                or not isinstance(rule.action, Speak)
                or rule.move_recipient
                or rule.client_accept
                or rule.client_copy
                or rule.client_action
                or rule.script_id
                or rule.event_id
                or rule.turn_in_on_interaction
                or rule.turn_in_on_move
                or rule.turn_in_on_defeat
                or rule.turn_in_on_public_move
                or rule.arrival_report
            ):
                raise ValueError(f"Unverified manual dialogue for mission {key}")
            supported_types = REVIEWED_DIALOGUE_TYPES
        open_defeat = isinstance(rule.action, LootAction) and rule.action.loot.open_defeat_type is not None
        if open_defeat:
            pair = rule.action.loot.open_defeat_type
            expected_event = key if pair == [2, 6] or (pair == [2, 2] and rule.event_id is not None) else None
            if (
                rule.mission_id != key
                or rule.open_at_npc
                or rule.open_at_delivery
                or rule.turn_in_on_defeat
                or rule.automatic_from
                or rule.branch
                or rule.script_id
                or rule.event_id != expected_event
            ):
                raise ValueError(f"Open defeat {key} requires an exact manual NPC route")
            supported_types = (tuple(rule.action.loot.open_defeat_type),)
        invitation_mode = rule.client_accept is not None
        automatic = key in automatic_ids
        mount_ride = isinstance(rule.action, MountRide)
        if rule.turn_in_trigger and (
            catalog[key][0]
            or catalog[key][2] not in (CATALOG_TURN_IN_DIALOGUE_TYPES if rule.automatic_from else ((3, 3),))
            or not isinstance(rule.action, Speak)
            or not inspection_at_target(placement)
            or int(row["ScriptID"]) > 0
            or int(row["EventTriggerID"]) > 0
            or (rule.automatic_from and (rule.mission_id != key or key not in verified_completions))
        ):
            raise ValueError(f"Incompatible story completion trigger for mission {key}")
        if rule.turn_in_trigger and rule.automatic_from:
            supported_types = CATALOG_TURN_IN_DIALOGUE_TYPES
        automatic_dialogue = automatic and isinstance(rule.action, Speak)
        giverless = invitation_mode or automatic or rule.accept_in_arrival
        dialogue_event = (
            rule.dialogue_event
            and isinstance(rule.action, Speak)
            and key in dialogue_events
            and rule.event_id == key
            and bool(parents)
            and not giverless
            and not (
                rule.open_at_npc or rule.open_at_delivery or rule.local_parents or rule.client_steps or rule.branch
            )
            and not (rule.client_copy or rule.client_action or rule.move_recipient or rule.turn_in_on_interaction)
        )
        client_objective = rule.client_action or (invitation_mode and isinstance(rule.action, ReachAction))
        travel = isinstance(rule.action, Arrival)
        pickup_departure = key in departures
        if travel and (
            (rule.action.departure_radius is not None) != pickup_departure
            or (
                pickup_departure
                and (
                    survey_destination(row | placement | triggers[key]) != rule.action.arrival_scene
                    or (rule.event_id and rule.event_id != key)
                )
            )
        ):
            raise ValueError(f"Incompatible departure area for mission {key}")
        arrival_walk = rule.turn_in_on_move
        public_walk = rule.turn_in_on_public_move
        arrival_defeat = rule.turn_in_on_defeat
        arrival_report = rule.arrival_report
        arrival_continuation = arrival_walk or arrival_defeat or arrival_report
        plain_auto_walk = arrival_walk and automatic and not rule.script_id and not rule.event_id
        if rule.accept_in_arrival:
            if (
                not arrival_walk
                or not isinstance(rule.action, ReachAction)
                or rule.action.reach.point != "target"
                or rule.action.reach.target_height is not None
                or len(parents) != 1
                or rule.mission_id != key
                or rule.client_steps
                or rule.local_parents
                or rule.client_accept
                or rule.branch
                or automatic
                or catalog[parents[0]][1] != {"NextMisID0": key}
                or not private_walk_shape(row | placement | triggers[key])
            ):
                raise ValueError(f"Incompatible private walk for mission {key}")
            validate_walk_source(root, key, resolved[parents[0]], placement, rule)
        if plain_auto_walk:
            if (
                not isinstance(rule.action, ReachAction)
                or rule.action.reach.point != "target"
                or rule.action.reach.target_height is not None
                or len(parents) != 1
                or rule.mission_id != key
                or len(rule.automatic_from or ()) != 1
                or rule.automatic_from[0].mission_id != parents[0]
                or rule.automatic_from[0].column != "NextMisID0"
                or rule.client_steps
                or rule.local_parents
                or rule.client_accept
                or rule.branch
                or rule.choice_prerequisite
                or rule.turn_in_trigger
                or rule.pickup_counts
                or rule.excluded_missions
                or not resolved[parents[0]].get("turn_in_on_move")
                or not private_walk_shape(row | placement | triggers[key], automatic=True)
            ):
                raise ValueError(f"Incompatible automatic private survey for mission {key}")
            validate_walk_source(root, key, resolved[parents[0]], placement, rule)
        if arrival_defeat:
            supported_types = ((2, 2),)
        if arrival_walk or arrival_report:
            supported_types = ((2, 5),)
        if (
            isinstance(rule.action, Wait)
            and parents
            and not automatic
            and not rule.event_id
            and not rule.client_steps
            and int(placement["ComitNpcDataID"]) > 0
            and int(placement["TarNpcDataID0"]) <= 0
        ):
            supported_types = (*supported_types, (4, 7))
        if client_objective:
            supported_types = ((2, 14),)
        direct_contact = int(placement["TarNpcDataID0"]) <= 0 or (
            int(placement["TarNpcDataID0"]) == int(placement["ComitNpcDataID"])
            and int(placement["TarNpcSceneID0"]) == int(placement["ComitNpcSceneID"])
        )
        area_interaction = (
            rule.turn_in_on_interaction
            and catalog[key][2] == (2, 3)
            and not giverless
            and not rule.client_action
            and isinstance(rule.action, ReachAction)
            and rule.action.reach.point == "delivery"
            and rule.action.reach.target_kind == "area"
            and rule.action.reach.requires_interaction
            and int(placement["ComitNpcDataID"]) <= 0
            and int(placement["TarNpcDataID0"]) <= 0
            and int(placement["TarNpcSceneID0"]) == int(placement["ComitNpcSceneID"])
            and all(float(placement[f"TarPos{axis}0"]) == float(placement[f"ComitPos{axis}"]) for axis in "XYZ")
        )
        if (
            sum((invitation_mode, automatic, rule.client_copy, rule.client_action)) > 1
            or (not automatic and catalog[key][0] != (client_objective or rule.client_copy))
            or (invitation_mode and not isinstance(rule.action, (ReachAction, Copy)))
            or (rule.client_copy and (not isinstance(rule.action, Copy) or rule.branch is None))
            or (
                rule.client_action
                and (
                    not isinstance(rule.action, ReachAction)
                    or rule.action.reach.point != "target"
                    or not rule.action.reach.requires_interaction
                )
            )
            or (
                automatic
                and (
                    rule.branch is not None
                    or not (
                        isinstance(rule.action, (Immediate, MountRide, ReachLevel, PaySilver))
                        or automatic_dialogue
                        or arrival_continuation
                        or extended_walk
                    )
                )
            )
            or (
                public_walk
                and (
                    not parents
                    or giverless
                    or not isinstance(rule.action, ReachAction)
                    or rule.action.reach.point != "target"
                    or rule.action.reach.requires_interaction
                    or rule.action.reach.target_kind != "area"
                    or rule.turn_in_on_interaction
                    or rule.report_at_area
                    or rule.public_transfer
                    or rule.move_recipient
                    or rule.branch
                    or rule.client_steps
                    or rule.client_copy
                    or rule.client_action
                    or arrival_continuation
                    or not public_walk_shape(catalog[key][2], row | placement | triggers[key])
                )
            )
            or (mount_ride and (not automatic or rule.turn_in_on_interaction or rule.client_action))
            or (
                arrival_walk
                and (
                    (not automatic and not rule.accept_in_arrival)
                    or not isinstance(rule.action, ReachAction)
                    or rule.action.reach.requires_interaction
                    or rule.action.reach.target_kind != "area"
                    or rule.turn_in_on_interaction
                    or (not rule.accept_in_arrival and row["IsCanAbandon"] != "0")
                )
            )
            or (
                arrival_report
                and (
                    not automatic
                    or not isinstance(rule.action, ReachAction)
                    or rule.action.reach.point != "delivery"
                    or rule.action.reach.requires_interaction
                    or rule.action.reach.target_kind != "area"
                    or arrival_walk
                    or arrival_defeat
                    or rule.turn_in_on_interaction
                    or row["IsCanAbandon"] != "0"
                    or not direct_contact
                    or int(placement["ComitNpcDataID"]) <= 0
                    or int(placement["TarNpcDataID0"]) != int(placement["ComitNpcDataID"])
                    or not math.dist(
                        (float(placement[f"TarPos{axis}0"]) for axis in "XYZ"),
                        (float(placement[f"ComitPos{axis}"]) for axis in "XYZ"),
                    )
                    <= rule.action.reach.radius
                )
            )
            or (catalog[key][2] == (2, 2) and not (arrival_defeat or open_defeat))
            or (
                arrival_defeat
                and (
                    not automatic
                    or not isinstance(rule.action, LootAction)
                    or rule.action.loot.per_defeat != 1
                    or arrival_walk
                    or rule.turn_in_on_interaction
                    or row["IsCanAbandon"] != "0"
                )
            )
            or (
                isinstance(rule.action, ReachAction)
                and rule.action.reach.target_height is not None
                and (not arrival_walk or rule.action.reach.point != "target")
            )
            or catalog[key][2] not in supported_types
            or (rule.dialogue_event and not dialogue_event)
            or (
                side_job
                and not open_defeat
                and ((giverless and not automatic_dialogue) or int(row["ScriptID"]) > 0 or not direct_contact)
            )
            or (
                isinstance(rule.action, Speak)
                and (
                    rule.action.visit_before_speech is not None
                    or (int(row["EventTriggerID"]) > 0 and not dialogue_event)
                )
            )
            or (
                not isinstance(rule.action, Copy)
                and (
                    rule.mounted_target_scene is not None
                    or rule.return_point is not None
                    or rule.entry_source != "catalog"
                )
            )
            or rule.logic_id != int(row["LogicID0"])
            or any(int(row[field]) > 0 for field in ("LogicID1", "LogicID2"))
            or max(0, int(row["ScriptID"])) != (rule.script_id or 0)
            or max(0, int(row["EventTriggerID"])) != (rule.event_id or 0)
            or int(row["AutoAccept"]) != int(automatic or key in trials or key in report_battles)
            or int(row["AutoComit"])
            != int(
                rule.turn_in_on_interaction
                or rule.story_entry
                or rule.turn_in_on_return
                or travel
                or mount_ride
                or arrival_walk
                or arrival_defeat
                or public_walk
                or key in choice_ids
            )
            or (
                travel
                and (
                    rule.turn_in_on_interaction
                    or giverless
                    or (not pickup_departure and not rule.portal_entry and row["IsCanAbandon"] != "0")
                )
            )
            or (rule.turn_in_on_interaction and not (area_interaction or (rule.client_action and rule.event_id)))
            or (key in object_targets and not rule.turn_in_on_interaction)
            or row["IsCanAbandon"] not in ("0", "1")
        ):
            raise ValueError(f"Unsupported authored action for mission {key}")
        if rule.client_steps and any(resolved[parent].get("auto_accept_next") == key for parent in parents):
            raise ValueError(f"Automatic acceptance conflicts with client steps for mission {key}")
        if mount_ride:
            parent_scenes = {resolved[parent]["scene_class"] for parent in parents}
            if len(parent_scenes) != 1 or any(
                int(placement[field]) > 0
                for field in ("ComitNpcSceneID", "ComitNpcDataID", "TarNpcSceneID0", "TarNpcDataID0")
            ):
                raise ValueError(f"Training ride {key} requires one inherited scene and no mounted contact")
            (city,) = parent_scenes
        elif rule.accept_in_arrival or plain_auto_walk:
            city = int(placement["TarNpcSceneID0"])
        else:
            city = int(
                placement["ComitNpcSceneID"]
                if giverless or rule.open_at_delivery or rule.accept_at_report
                else placement["AceptNpcSceneID"]
            )
        if rule.letter_portal_id:
            bind_letter_portal(key, rule.letter_portal_id, parents[0], city, resolved, scenes)
        elif any(handoff_scene(resolved[parent], scenes) != city for parent in parents):
            raise ValueError(f"Unconfigured cross-map route for mission {key}")
        if extended_walk and (
            city not in scenes
            or not scenes[city].supports_public_return
            or scenes[city].arrival_only
            or not scenes[city].require_ground_contact
            or scenes[city].ground is None
        ):
            raise ValueError(f"Unverified public walk report scene for mission {key}")
        flight = ("AceptIsFly", "TarPosIsFly0") if rule.portal_entry else ("AceptIsFly", "ComitIsFly", "TarPosIsFly0")
        if any(int(placement[field]) != (-1 if rule.grounded_if_unspecified else 0) for field in flight):
            raise ValueError(f"Unsupported flying objective for mission {key}")
        if arrival_continuation and (city not in scenes or not scenes[city].arrival_only):
            raise ValueError(f"Mission {key} requires a private arrival scene")
        personal = inherited_contacts(resolved, parents, city) if not rule.public_transfer and not rule.branch else {}
        if rule.report_only_dialogue and not automatic:
            confirmed = manual_report_contacts[key]
            for prefix in ("Acept", "Comit"):
                npc = int(placement[f"{prefix}NpcDataID"])
                point = tuple(float(placement[f"{prefix}Pos{axis}"]) for axis in "XYZ")
                existing = [actor for actor in scenes[city].npcs if actor.data_id == npc] if city in scenes else []
                if (
                    confirmed is None
                    or npc in personal
                    or (len(existing) != 1 or existing[0].position[::2] != point[::2])
                    and npc not in confirmed
                ):
                    raise ValueError(f"Unverified static report-only contact for mission {key}")
        giver = (
            None
            if giverless or rule.open_at_delivery or rule.accept_at_report
            else contact(
                key,
                placement,
                city,
                "Acept",
                scenes,
                actors,
                allow_area=pickup_departure,
                personal=personal,
                correct_height=rule.correct_contact_height in ("giver", "both"),
            )
        )
        if pickup_departure:
            giver["radius"] = rule.action.departure_radius
        if parent_id := rule.accept_at_report:
            if (
                parents != [parent_id]
                or rule.mission_id != key
                or catalog[parent_id][0]
                or catalog[parent_id][1] != {"NextMisID0": key}
                or rule.local_parents
                or rule.client_steps
                or rule.branch
                or rule.move_recipient
                or rule.report_at_area
                or giverless
                or not isinstance(rule.action, ReachAction)
                or rule.action.reach.point != "delivery"
                or rule.action.reach.requires_interaction
                or not report_search(catalog[key][2], row | placement | triggers[key])
            ):
                raise ValueError(f"Unverified search handoff for mission {key}")
            previous = resolved[parent_id]
            giver = previous.get("turn_in_npc")
            if (
                not giver
                or not giver.get("data_id")
                or giver["data_id"] == int(placement["ComitNpcDataID"])
                or giver.get("scene_class", previous["scene_class"]) != city
                or previous.get("enter_scene_on_turn_in")
            ):
                raise ValueError(f"Missing prior report contact for mission {key}")
            giver = giver.copy()
        if rule.public_transfer:
            destination = int(placement["ComitNpcSceneID"])
            if (
                len(parents) != 1
                or not giver
                or not isinstance(rule.action, Speak)
                or rule.branch
                or rule.client_steps
                or rule.local_parents
                or rule.move_recipient
                or not travels_with_reporter(catalog[key][2], row | placement | triggers[key])
                or not scenes[city].supports_public_return
                or destination not in scenes
                or not scenes[destination].supports_public_return
                or not scenes[destination].accepts_entry_position(
                    scenes[destination].spawn, scenes[destination].ground_profile
                )
            ):
                raise ValueError(f"Incompatible public delivery for mission {key}")
            giver["scene_class"] = city
            city = destination
        elif rule.branch and isinstance(rule.action, Speak):
            destination = int(placement["ComitNpcSceneID"])
            if (
                len(parents) != 1
                or not giver
                or rule.branch.profession not in professions
                or catalog[key][2] != (2, 3)
                or not scenes[city].arrival_only
                or destination not in scenes
                or scenes[destination].arrival_only
                or not resolved[parents[0]].get("arrival_report")
                or not rule.script_id
                or rows[parents[0]]["ScriptID"] != str(rule.script_id)
                or int(placement["TarNpcDataID0"]) <= 0
                or int(placement["AceptNpcDataID"]) != resolved[parents[0]]["turn_in_npc"]["data_id"]
            ):
                raise ValueError(f"Incompatible profession exit for mission {key}")
            giver["scene_class"] = city
            city = destination
            professions = {rule.branch.profession}
        target_report = rule.report_at_area and catalog[key][2] == (4, 5)
        if target_report:
            if (
                not isinstance(rule.action, ReachAction)
                or rule.action.reach.point != "target"
                or rule.action.reach.requires_interaction
                or rule.action.reach.target_kind != "area"
                or rule.event_id
                or triggers[key]["AutoAcceptTrigerType"] not in ("0", "1")
                or not reports_at_target(placement)
            ):
                raise ValueError(f"Unsupported search report for mission {key}")
            delivery = None
        elif isinstance(rule.action, ReachAction) and rule.action.reach.point == "giver":
            if (
                not giver
                or catalog[key][2] != (2, 3)
                or not rule.event_id
                or not rule.action.reach.requires_interaction
                or int(placement["TarNpcSceneID0"]) in (city, 0)
                or int(placement["TarNpcSceneID0"]) < 0
                or int(placement["TarNpcDataID0"]) > 0
                or any(int(placement[field]) > 0 for field in ("ComitNpcSceneID", "ComitNpcDataID"))
                or any(float(placement[f"ComitPos{axis}"]) != -1 for axis in "XYZ")
            ):
                raise ValueError(f"Unverified departure conversation for mission {key}")
            delivery = giver
        elif travel:
            if rule.portal_entry:
                parent = resolved[parents[0]]
                if parent.get("auto_accept_next") or parent.get("scene_class") != city:
                    raise ValueError(f"Incompatible active portal prerequisite for mission {key}")
                validate_portal_arrival(root, key, city, rule.action.arrival_scene, catalog=catalog)
                validate_portal_scene(root, key, scenes, city, rule.action.arrival_scene)
                if key in area_prerequisites and area_prerequisites[key]["scene_class"] != city:
                    raise ValueError(f"Area prerequisite requires the portal source scene for mission {key}")
            else:
                validate_mounted_arrival(
                    root, key, placement, scenes, city, rule.action.arrival_scene, pickup_departure=pickup_departure
                )
            delivery = None
        elif arrival_defeat or public_walk or (arrival_walk and rule.action.reach.point == "target"):
            if int(placement["ComitNpcDataID"]) > 0 or any(float(placement[f"ComitPos{axis}"]) >= 0 for axis in "XYZ"):
                raise ValueError(f"Mission {key} has a different delivery contact")
            delivery = None
        elif rule.client_action:
            if any(int(placement[field]) > 0 for field in ("ComitNpcSceneID", "ComitNpcDataID")):
                raise ValueError(f"Client area action has an incompatible delivery for mission {key}")
            target_id = int(placement["TarNpcDataID0"])
            if key in object_targets:
                if target_id <= 0 or float(actors[target_id]["DialogRadius"]) != rule.action.reach.radius:
                    raise ValueError(f"Client object target or radius is incompatible for mission {key}")
            elif target_id > 0:
                raise ValueError(f"Client area action has an incompatible target for mission {key}")
            delivery = None
        elif mount_ride:
            delivery = None
        else:
            delivery = contact(
                key,
                placement,
                city,
                "Comit",
                scenes,
                actors,
                allow_area=True,
                move_recipient=rule.move_recipient or rule.temporary_report,
                personal=personal,
                correct_height=rule.correct_contact_height in ("delivery", "both"),
            )
        if (rule.grounded_if_unspecified or rule.letter_portal_id) and (
            not delivery
            or "data_id" not in delivery
            or scenes[city].ground.in_water(delivery["position"])
            or not scenes[city].accepts_entry_position(delivery["position"], scenes[city].ground_profile)
        ):
            raise ValueError(f"Unverified grounded letter report for mission {key}")
        if rule.open_at_delivery:
            if "data_id" not in delivery:
                raise ValueError(f"Missing delivery actor for mission {key}")
            giver = delivery
        if (
            rule.report_at_area
            and not target_report
            and (
                not isinstance(rule.action, ReachAction)
                or catalog[key][2] != (2, 5)
                or rule.action.reach.point != "target"
                or rule.action.reach.requires_interaction
                or not delivery
                or "data_id" in delivery
                or not giver
                or int(placement["TarNpcDataID0"]) > 0
                or delivery["position"] in ([-1, -1, -1], [0, 0, 0])
            )
        ):
            raise ValueError(f"Unsupported walking report for mission {key}")
        if rule.move_recipient and (
            not giver or not delivery or "data_id" not in delivery or not isinstance(rule.action, (ReachAction, Speak))
        ):
            raise ValueError(f"Unsupported personal recipient for mission {key}")
        if rule.fallback_reward is not None:
            if int(row["BonusID"]) > 0:
                raise ValueError(f"Fallback reward conflicts with bonus reference for mission {key}")
            reward = rule.fallback_reward.model_dump(exclude_none=True)
        else:
            reward = fixed_reward(rewards, row, key)
        mission = dict(
            mission_id=key,
            **({"move_recipient": True} if rule.move_recipient else {}),
            **({"temporary_report": True} if rule.temporary_report else {}),
            scene_class=city,
            **({"excluded_missions": rule.excluded_missions} if rule.excluded_missions else {}),
            **({"prerequisite_any_of": parents} if parents else {"prerequisite_id": None}),
            npc=giver,
            **({"turn_in_npc": delivery} if not mount_ride else {}),
            can_abandon=row["IsCanAbandon"] == "1" and not automatic and (not travel or rule.portal_entry),
            **reward,
        )
        if key in area_prerequisites:
            mission["area_prerequisite"] = area_prerequisites[key]
        if rule.pickup_counts:
            step_id = collection_steps[key]
            step = speech_step_placements[step_id]
            pickup = pickups[step_id]
            if (
                len(parents) != 1
                or not rule.mission_id
                or pickup["scene_class"] != city
                or any(int(step[name]) for name in ("AceptIsFly", "ComitIsFly"))
            ):
                raise ValueError(f"Incompatible pickup route for mission {key}")
            parent = resolved[parents[0]]
            if pickup_departure:
                if (
                    not parent.get("turn_in_on_public_move")
                    or catalog[step_id][2] != (2, 9)
                    or rows[step_id]["AutoAccept"] != "1"
                    or rows[step_id]["AutoComit"] != "0"
                    or int(step["AceptNpcSceneID"]) != city
                    or int(step["AceptNpcDataID"]) != -1
                    or int(step["ComitNpcSceneID"]) != city
                    or int(step["ComitNpcDataID"]) != -1
                    or any(float(step[f"ComitPos{axis}"]) != float(placement[f"AceptPos{axis}"]) for axis in "XYZ")
                ):
                    raise ValueError(f"Incompatible pickup departure for mission {key}")
            elif contact(step_id, step, city, "Acept", scenes, actors, correct_height=True) != parent.get(
                "turn_in_npc"
            ) or not (
                (
                    automatic_dialogue
                    and catalog[step_id][2] == (3, 9)
                    and rows[step_id]["AutoComit"] == "1"
                    and all(
                        float(step["Comit" + name]) == -1
                        for name in ("NpcDataID", "NpcSceneID", "PosX", "PosY", "PosZ")
                    )
                    and inspection_at_target(placement)
                )
                or (
                    not giverless
                    and isinstance(rule.action, LootAction)
                    and catalog[step_id][2] in ((2, 9), (4, 9))
                    and rows[step_id]["AutoComit"] == "0"
                    and contact(step_id, step, city, "Comit", scenes, actors, correct_height=True) == giver
                )
            ):
                raise ValueError(f"Incompatible pickup route for mission {key}")
            mission["pickup_prerequisite"] = pickup
        if (
            giverless
            and not automatic_dialogue
            and (
                int(placement["AceptNpcDataID"]) > 0
                or (
                    int(placement["AceptNpcSceneID"]) > 0
                    and not (arrival_continuation and int(placement["AceptNpcSceneID"]) == city)
                )
                or (arrival_continuation and any(float(placement[f"AceptPos{axis}"]) >= 0 for axis in "XYZ"))
            )
        ):
            raise ValueError(f"Giverless mission {key} has a mounted acceptance contact")
        if invitation_mode:
            invitation = rule.client_accept
            admitted = set(invitation.allowed_professions)
            if (
                invitation.logic_id != rule.logic_id
                or not admitted <= professions
                or "data_id" not in delivery
                or (isinstance(rule.action, ReachAction) and not rule.action.reach.requires_interaction)
                or (isinstance(rule.action, Copy) and (set(rule.action.copy_scene.allowed_professions) != admitted))
            ):
                raise ValueError(f"Incompatible client milestone for mission {key}")
            mission["client_accept"] = invitation.model_dump(exclude_none=True)
            professions = admitted
        if isinstance(rule.action, LootAction):
            npc_id = int(placement["TarNpcDataID0"])
            if (
                city != int(placement["TarNpcSceneID0"])
                or npc_id <= 0
                or (not arrival_defeat and npc_id in (giver["data_id"], delivery.get("data_id")))
            ):
                raise ValueError(f"Invalid defeat target for mission {key}")
            loot = rule.action.loot
            if open_defeat:
                verified_open_defeat(
                    defeat_rows, key, loot.count, loot.open_defeat_type, scenes[city], event_id=rule.event_id
                )
            scenes[city] = spawn_defeat_targets(
                key, scenes[city], placement, npc_id, actors[npc_id], loot, giver=giver, recipient=delivery
            )
            mission["action"] = {"loot": {"npc_data_id": npc_id, "count": loot.count, "per_defeat": loot.per_defeat}}
            if open_defeat:
                mission["action"]["loot"]["personal_targets"] = True
            if arrival_defeat:
                mission["turn_in_on_defeat"] = True
                del mission["turn_in_npc"]
        elif isinstance(rule.action, Copy):
            copy = rule.action.copy_scene
            admitted = set(copy.allowed_professions)
            if not admitted <= professions:
                raise ValueError(f"Mission copy {key} has no route for professions {sorted(admitted - professions)}")
            if rule.return_point is not None:
                if copy.return_position is not None:
                    raise ValueError(f"Choose one copy return position for mission {key}")
                contact_point = giver if rule.return_point == "giver" else delivery
                copy.return_position = list(scenes[city].ground.resolve_entry(contact_point["position"]))
            validate_copy_route(root, key, placement, scenes, city, copy, rule)
            if rule.turn_in_on_return:
                if rule.event_id != key:
                    raise ValueError(f"Unverified automatic encounter event for mission {key}")
                mission["turn_in_on_return"] = True
            mission["action"] = decode_nulls(rule.action.model_dump(exclude_none=True))
            professions = admitted
        elif isinstance(rule.action, Speak):
            if (
                "data_id" not in delivery
                or not direct_contact
                or (
                    int(placement["TarNpcSceneID0"]) > 0
                    and (
                        int(placement["TarNpcSceneID0"]) != city
                        or any(
                            float(placement[f"TarPos{axis}0"]) != float(placement[f"ComitPos{axis}"]) for axis in "XZ"
                        )
                    )
                )
            ):
                raise ValueError(f"Invalid dialogue contact for mission {key}")
            mission["action"] = rule.action.model_dump(exclude_none=True)
            if rule.branch:
                mission["transfer_profession"] = rule.branch.profession
            elif rule.public_transfer:
                mission["public_transfer"] = True
            if rule.choice_prerequisite is not None:
                if (
                    parents != [rule.choice_prerequisite]
                    or delivery != resolved[parents[0]].get("turn_in_npc")
                    or not inspection_at_target(placement)
                ):
                    raise ValueError(f"Unverified choice successor contact for mission {key}")
                mission["choice_prerequisite"] = rule.choice_prerequisite
            if (automatic_dialogue or rule.report_only_dialogue) and not rule.pickup_counts:
                visit = automatic_dialogue_visit(
                    key,
                    rule,
                    placement,
                    city,
                    scenes,
                    actors,
                    resolved,
                    parents,
                    delivery,
                    speech_step_placements,
                    allow_handoff=side_job and not rule.script_id and not rule.event_id,
                )
                if visit is not None:
                    mission["action"]["visit_before_speech"] = visit
        elif isinstance(rule.action, ChooseBranch):
            if (
                len(parents) != 1
                or not giver
                or giver != delivery
                or delivery != resolved[parents[0]].get("turn_in_npc")
                or not scenes[city].require_ground_contact
                or scenes[city].arrival_only
            ):
                raise ValueError(f"Unverified stationary choice contact for mission {key}")
            mission["action"] = rule.action.model_dump()
        elif travel:
            del mission["turn_in_npc"]
            mission["action"] = {"arrival_scene": rule.action.arrival_scene}
        elif mount_ride:
            mission["action"] = rule.action.model_dump()
        elif isinstance(rule.action, RefineGear):
            if len(parents) != 1 or not giver or giver != delivery:
                raise ValueError(f"Unverified workshop source for mission {key}")
            if not rule.client_steps and resolved[parents[0]].get("turn_in_npc") != giver:
                raise ValueError(f"Unverified workshop mentor for mission {key}")
            granted = resolved[parents[0]].get("profession_items", {})
            if (
                not professions
                or not set(map(str, professions)) <= granted.keys()
                or set(granted.values()) != set(rule.action.refine_gear.item_ids)
            ):
                raise ValueError(f"Incomplete workshop equipment for mission {key}")
            mission["action"] = rule.action.model_dump()
        elif isinstance(rule.action, (Immediate, Wait, ReachLevel, PaySilver)):
            if (isinstance(rule.action, Immediate) and not rule.action.complete_on_accept) or "data_id" not in delivery:
                raise ValueError(f"Invalid acceptance or countdown objective for mission {key}")
            mission["action"] = rule.action.model_dump()
        else:
            reach = rule.action.reach
            if catalog[key][2][1] == 5 and not (arrival_walk or arrival_report):
                target = [float(placement[f"TarPos{axis}0"]) for axis in "XYZ"]
                if reach.point == "delivery":
                    if (
                        not delivery
                        or "data_id" not in delivery
                        or target != [-1.0, -1.0, -1.0]
                        or not direct_contact
                        or (
                            int(placement["TarNpcSceneID0"]) > 0
                            and int(placement["TarNpcDataID0"]) != delivery["data_id"]
                        )
                    ):
                        raise ValueError(f"Missing unambiguous delivery objective for mission {key}")
                elif target in ([-1.0, -1.0, -1.0], [0.0, 0.0, 0.0]):
                    raise ValueError(f"Missing local target coordinates for mission {key}")
            if reach.point in ("delivery", "giver"):
                point = delivery["position"]
            else:
                if city != int(placement["TarNpcSceneID0"]):
                    raise ValueError(f"Missing local target for mission {key}")
                point = [float(placement[f"TarPos{axis}0"]) for axis in "XYZ"]
            ground = scenes[city].ground
            if reach.target_height is not None:
                x, y, z = point
                heights = {height for height in ground.surfaces_at(x, z) if abs(height - reach.target_height) <= 0.001}
                if len(heights) != 1 or abs(y - reach.target_height) > 2 * ground.step:
                    raise ValueError(f"Invalid authored objective height for mission {key}")
                point = [x, heights.pop(), z]
            if not rule.grounded_if_unspecified:
                point = (
                    public_walk_point(key, scenes[city], point, reach.radius)
                    if public_walk
                    else grounded_objective(key, city, point, ground)
                )
            if extended_walk and (
                ground.in_water(point)
                or not ground.on_surface(point)
                or not scenes[city].accepts_entry_position(point, scenes[city].ground_profile)
            ):
                raise ValueError(f"Unverified grounded public walk report for mission {key}")
            mission["action"] = dict(
                position=list(point), radius=reach.radius, requires_interaction=reach.requires_interaction
            )
            if arrival_report:
                mission["arrival_report"] = True
            elif public_walk:
                mission["turn_in_on_public_move"] = True
                del mission["turn_in_npc"]
            elif arrival_walk:
                mission["turn_in_on_move"] = True
                if rule.accept_in_arrival:
                    mission["accept_in_arrival"] = True
                if delivery is None:
                    del mission["turn_in_npc"]
            elif delivery is None:
                mission["turn_in_npc"] = dict(position=list(point), radius=reach.radius)
                if rule.turn_in_on_interaction:
                    mission["turn_in_on_interaction"] = True
            elif "data_id" not in delivery and not rule.report_at_area:
                if reach.point != "delivery" or not reach.requires_interaction:
                    raise ValueError(f"Area delivery requires a local interaction for mission {key}")
                mission["turn_in_npc"] = dict(position=list(point), radius=reach.radius)
                mission["turn_in_on_interaction"] = True
        if automatic and rule.choice_prerequisite is None:
            for parent in parents:
                if "auto_accept_next" in resolved[parent]:
                    raise ValueError(f"Multiple automatic follow-ups for mission {parent}")
                resolved[parent]["auto_accept_next"] = key
        if rule.prerequisite_alternatives is not None:
            record(
                "game_mission_prerequisite_alternatives",
                mission_id=key,
                available=parents,
                pending=sorted(set(rule.prerequisite_alternatives) - set(parents)),
            )
        resolved[key] = mission
        reachable[key] = professions
        additions.append(mission)
    for mission in additions:
        if gate := selected[mission["mission_id"]].refinement_prerequisite:
            mission["refinement_prerequisite"] = gate.model_dump()
        if access := selected[mission["mission_id"]].access:
            mission["access"] = access
    for key, target_id in object_targets.items():
        scene = scenes[int(placements[key]["TarNpcSceneID0"])]
        if any(actor.data_id == target_id for actor in scene.npcs):
            raise ValueError(f"Client object is already registered as a scene NPC for mission {key}")
    return additions


def report_search(pair, row):
    """Match manual side searches with only a mounted destination and no extra actions.

    Args:
        pair: Catalog mission and objective types.
        row: Mounted flags, actions and coordinates.

    Returns:
        Whether an explicit local handoff can supply the missing giver.
    """
    return (
        pair == (4, 5)
        and all(row[name] == "0" for name in ("AutoAccept", "AutoComit", "AutoAcceptTrigerType"))
        and all(int(row[name]) <= 0 for name in ("ScriptID", "EventTriggerID", "LogicID1", "LogicID2"))
        and all(
            float(row[prefix + field + suffix]) == -1
            for prefix, suffix in (("Acept", ""), ("Tar", "0"))
            for field in ("NpcDataID", "NpcSceneID", "PosX", "PosY", "PosZ")
        )
        and int(row["ComitNpcSceneID"]) > 0
        and int(row["ComitNpcDataID"]) > 0
        and any(float(row["ComitPos" + axis]) != -1 for axis in "XYZ")
    )


def inspection_at_target(placement):
    """Match a missing giver and one exact contact for an automatic inspection.

    Args:
        placement: Numeric acceptance, target and hand-in fields.

    Returns:
        Whether the target identifies the same mounted actor and location as the hand-in.
    """
    return (
        all(int(placement[f"AceptNpc{field}"]) == -1 for field in ("DataID", "SceneID"))
        and all(float(placement[f"AceptPos{axis}"]) == -1 for axis in "XYZ")
        and all(
            int(placement[f"TarNpc{field}0"]) == int(placement[f"ComitNpc{field}"]) > 0
            for field in ("DataID", "SceneID")
        )
        and all(float(placement[f"TarPos{axis}0"]) == float(placement[f"ComitPos{axis}"]) for axis in "XYZ")
    )


def story_entry_npc(pair, row):
    """Find the real report actor of a manual unassigned story dialogue.

    Args:
        pair: Mounted mission and logic types.
        row: Mounted trigger, script, and contact data.

    Returns:
        The positive NPC ID, or None for any incompatible objective.
    """
    if (
        pair != (2, 3)
        or row["AutoAccept"] != "0"
        or row["AutoComit"] != "1"
        or row["AutoAcceptTrigerType"] not in ("0", "1")
        or any(int(row[name]) > 0 for name in ("ScriptID", "EventTriggerID", "LogicID1", "LogicID2"))
        or any(int(row[name]) != 0 for name in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"))
        or not inspection_at_target(row)
        or not all(math.isfinite(float(row[f"ComitPos{axis}"])) for axis in "XYZ")
        or all(float(row[f"ComitPos{axis}"]) == -1 for axis in "XYZ")
    ):
        return None
    return int(row["ComitNpcDataID"])


def story_entry_access(key, gate, available):
    """Require an authored positive history gate with a reachable completion.

    Args:
        key: Local story mission ID.
        gate: Authored role conditions retained by the runtime mission.
        available: Server mission IDs available to satisfy the gate.

    Returns:
        Whether at least one history constraint and its references are available.
    """
    access = MissionAccess.parse(gate, key) if gate else None
    return bool(
        access
        and (access.any_of or access.all_of)
        and set(access.all_of) <= available
        and (not access.any_of or set(access.any_of) & available)
    )


def review_story_entries(root, catalog, fields, candidates):
    """Require an unlinked story report and confirmed peaceful dialogue membership.

    Args:
        root: Mounted numeric tables.
        catalog: Complete mission links and type pairs.
        fields: Mounted acceptance and contact data by candidate mission ID.
        candidates: Explicit local story entry approvals.

    Returns:
        Refusal reasons by mission ID, excluding verified contacts.
    """
    if not candidates:
        return {}
    links = predecessor_links(catalog, candidates)
    contacts = {
        key: (npc,)
        for key in candidates
        if not catalog[key][0] and not links[key] and (npc := story_entry_npc(catalog[key][2], fields[key]))
    }
    rejected = {key: "story_entry_condition" for key in candidates if key not in contacts}
    membership = dialogue_membership(root, contacts)
    rejected.update({key: "dialogue_condition" for key in contacts.keys() - membership})
    rejected.update(additional_conversation_checks(root, catalog, {key: contacts[key] for key in membership}))
    return rejected


def review_catalog_turn_in_dialogues(root, catalog, fields, approvals):
    """Verify explicitly approved trigger-three assignments after a real server report.

    Args:
        root: Mounted numeric catalog.
        catalog: Complete client flags and link graph.
        fields: Source conditions and contact positions indexed by child mission ID.
        approvals: Requested child-to-parent edges.

    Returns:
        Refusal reasons by child mission ID, excluding verified assignments.
    """
    if not approvals:
        return {}
    incoming = predecessor_links(catalog, approvals)
    rejected, contacts = {}, {}
    for key, parent in approvals.items():
        row = fields[key]
        if (
            parent not in catalog
            or catalog[parent][0]
            or incoming[key] != {parent: ["NextMisID0"]}
            or catalog[parent][1] != {"NextMisID0": key}
        ):
            rejected[key] = "catalog_turn_in_dependency"
            continue
        if (
            catalog[key][0]
            or catalog[key][2] not in CATALOG_TURN_IN_DIALOGUE_TYPES
            or row["AutoAccept"] != "1"
            or row["AutoComit"] != "0"
            or row["AutoAcceptTrigerType"] != "3"
            or any(int(row[name]) > 0 for name in ("ScriptID", "EventTriggerID", "LogicID1", "LogicID2"))
            or any(int(row[name]) != 0 for name in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"))
            or not inspection_at_target(row)
            or not all(math.isfinite(float(row[f"ComitPos{axis}"])) for axis in "XYZ")
            or all(float(row[f"ComitPos{axis}"]) == -1 for axis in "XYZ")
        ):
            rejected[key] = "catalog_turn_in_condition"
            continue
        contacts[key] = (int(row["ComitNpcDataID"]),)
    membership = dialogue_membership(root, contacts)
    rejected.update({key: "dialogue_condition" for key in contacts.keys() - membership})
    rejected.update(
        additional_conversation_checks(root, catalog, {key: contacts[key] for key in membership}, automatic=True)
    )
    return rejected


def automatic_dialogue_visit(
    key, rule, placement, city, scenes, actors, resolved, parents, delivery, steps, *, allow_handoff=False
):
    """Validate an automatic speaking route and its optional client-only waypoint.

    Args:
        key: New dialogue mission identifier.
        rule: Authored automatic predecessor and optional client step.
        placement: Numeric placement of the speaking mission.
        city: Registered city shared by the route.
        scenes: Mounted scenes used to validate and register contacts.
        actors: Numeric identities and dialogue radii of mounted NPCs.
        resolved: Already configured server missions.
        parents: Validated automatic predecessors.
        delivery: Mounted speaking contact.
        steps: Placements of declared client-only steps, keyed by their ID.
        allow_handoff: Permit an ordinary side-job report to a new confirmed contact.

    Returns:
        The mandatory waypoint for a client step, or None for a stationary
        dialogue or a verified inspection after an area report.

    Raises:
        ValueError: A contact, link, or waypoint is ambiguous or inconsistent.
    """
    error = f"Incompatible automatic dialogue route for mission {key}"
    if len(parents) != 1 or rule.mission_id is None:
        raise ValueError(error)
    parent = resolved[parents[0]]
    if rule.report_only_dialogue:
        previous = parent.get("turn_in_npc", parent.get("npc")) or {}
        scene = scenes[city]
        if (
            parent["scene_class"] != city
            or parent.get("enter_scene_on_turn_in")
            or parent.get("auto_accept_next")
            or scene.arrival_only
            or not scene.supports_public_return
            or not scene.require_ground_contact
            or not (
                parent.get("action", {}).get("read_message") is True
                or previous.get("data_id")
                and previous.get("scene_class", city) == city
            )
        ):
            raise ValueError(f"A report-only dialogue requires its available public predecessor for mission {key}")
        return None
    previous = parent.get("turn_in_npc", parent.get("npc"))
    if previous is None:
        raise ValueError(error)
    if rule.client_steps is None:
        if "data_id" not in previous:
            area = parent.get("action", {})
            if (
                not inspection_at_target(placement)
                or area.get("requires_interaction") is not False
                or area.get("position") != previous["position"]
                or area.get("radius") != previous["radius"]
                or not parent.get("npc")
                or parent.get("turn_in_on_move")
                or parent.get("turn_in_on_interaction")
            ):
                raise ValueError(error)
            return None
        if inspection_at_target(placement):
            return None
        acceptance = contact(
            key, placement, city, "Acept", scenes, actors, personal=inherited_contacts(resolved, parents, city)
        )
        handoff = (
            allow_handoff
            and delivery.get("data_id") != previous["data_id"]
            and int(placement["TarNpcDataID0"]) == delivery.get("data_id")
            and int(placement["TarNpcSceneID0"]) == city
            and all(float(placement[f"TarPos{axis}0"]) == float(placement[f"ComitPos{axis}"]) for axis in "XYZ")
        )
        if acceptance != previous or (delivery != previous and not handoff):
            raise ValueError(error)
        return None

    if len(rule.client_steps) != 1:
        raise ValueError(error)
    step_id = rule.client_steps[0]
    step = steps[step_id]
    if (
        int(placement["AceptNpcDataID"]) > 0
        or int(step["ComitNpcDataID"]) > 0
        or int(step["ComitNpcSceneID"]) != city
        or int(step["TarNpcSceneID0"]) != city
        or int(step["TarNpcDataID0"]) > 0
        or any(int(step[field]) for field in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"))
        or any(
            float(step[f"ComitPos{axis}"]) != float(placement[f"AceptPos{axis}"])
            or float(step[f"TarPos{axis}0"]) != float(placement[f"AceptPos{axis}"])
            for axis in "XYZ"
        )
    ):
        raise ValueError(error)
    acceptance = contact(step_id, step, city, "Acept", scenes, actors)
    if acceptance != previous or delivery != previous:
        raise ValueError(error)
    return contact(key, placement, city, "Acept", scenes, actors, allow_area=True)


def inherited_contacts(resolved, parents, city):
    """Find personal locations guaranteed by a chain of mandatory same-scene reports.

    Args:
        resolved: Already loaded runtime quests in dependency order.
        parents: Alternative prerequisite IDs for this step.
        city: Current map.

    Returns:
        Personal destination coordinates keyed by NPC data ID. Stop at an
        alternative or map boundary because the role's path may differ there.
    """
    contacts = {}
    while len(parents) == 1:
        previous = resolved[parents[0]]
        if previous["scene_class"] != city:
            break
        if previous.get("move_recipient"):
            npc = previous["turn_in_npc"]
            contacts[npc["data_id"]] = tuple(npc["position"])
        parents = previous.get("prerequisite_any_of") or (
            [previous["prerequisite_id"]] if previous.get("prerequisite_id") else []
        )
    return contacts


def contact(
    key,
    placement,
    city,
    prefix,
    cities,
    actors,
    *,
    allow_area=False,
    correct_height=False,
    move_recipient=False,
    personal=None,
):
    """Bind a mounted contact on supported ground and register its actor.

    Args:
        key: Quest ID for diagnostics.
        placement: Numeric fields from the mounted quest dictionary.
        city: Expected scene containing the contact.
        prefix: Acceptance or delivery field prefix.
        cities: Registered scenes, updated if the actor is missing.
        actors: Mounted NPC level, force and dialogue radius by data ID.
        allow_area: Permit a delivery location without an NPC.
        move_recipient: Resolve a second personal location for an existing contact.
        personal: Positions already established by mandatory earlier missions.
        correct_height: Permit a stale NPC height within one map unit on a unique surface.

    Returns:
        A runtime contact or delivery area.

    Raises:
        ValueError: A contact is absent, ambiguous or off navigable ground.
    """
    scene = cities.get(city)
    position = tuple(float(placement[prefix + "Pos" + axis]) for axis in "XYZ")
    if int(placement[prefix + "NpcSceneID"]) != city or scene is None or scene.ground is None:
        raise ValueError(f"Missing mission contact scene for {key}")
    actor_id = int(placement[prefix + "NpcDataID"])
    if not scene.ground.on_surface(position):
        if not correct_height or actor_id <= 0 or position in ((-1, -1, -1), (0, 0, 0)):
            raise ValueError(f"Mission contact lacks ground support for {key}")
        x, y, z = position
        heights = set(scene.ground.surfaces_at(x, z))
        if len(heights) != 1 or abs(y - min(heights)) > 1:
            raise ValueError(f"Mission contact lacks ground support for {key}")
        position = scene.ground.resolve_entry((x, min(heights), z))
        if not scene.accepts_saved_position(position, scene.ground_profile):
            raise ValueError(f"Mission contact lacks ground support for {key}")
    if actor_id <= 0:
        if not allow_area:
            raise ValueError(f"Missing acceptance actor for mission {key}")
        return dict(position=list(position), radius=0.5)
    matches = [actor for actor in scene.npcs if actor.data_id == actor_id]
    attrs = actors[actor_id]
    if personal and actor_id in personal:
        if move_recipient or len(matches) != 1 or personal[actor_id] != position:
            raise ValueError(f"Conflicting personal contact {actor_id} for mission {key}")
    elif move_recipient:
        if (
            len(matches) != 1
            or matches[0].position[::2] == position[::2]
            or not scene.accepts_saved_position(position, scene.ground_profile)
        ):
            raise ValueError(f"Expected a single moving recipient for mission {key}")
    elif matches:
        if (
            len(matches) != 1
            or matches[0].position[::2] != position[::2]
            or not scene.ground.supports_grounded_move(matches[0].position, position)
            or not scene.accepts_move(matches[0].position, position)
        ):
            raise ValueError(f"Ambiguous mission contact {actor_id} for {key}")
    else:
        actor = SceneNpc(
            server_id=2_000_000 + actor_id,
            data_id=actor_id,
            position=position,
            level=int(attrs["Level"]),
            force=int(attrs["ForceId"]),
        )
        if any(previous.server_id == actor.server_id for previous in scene.npcs):
            raise ValueError(f"Duplicate mission actor instance {actor_id} for {key}")
        cities[city] = replace(scene, npcs=(*scene.npcs, actor))
    return dict(data_id=actor_id, position=list(position), radius=float(attrs["DialogRadius"]))


def source_route_end(key, scene, start, path, area):
    """Revalidate every compact walking segment and the required final contact."""
    for point in path:
        point = tuple(point)
        if not scene.accepts_entry_position(point, scene.ground_profile) or not scene.accepts_move(start, point):
            raise ValueError(f"Unreachable source defeat route segment for mission {key}")
        start = point
    if not scene.reaches_objective(start, area, inclusive=False):
        raise ValueError(f"Source defeat route misses the objective for mission {key}")
    return start


def checked_source_defeat_positions(key, scene, placement, npc_id, loot, giver, recipient):
    """Check real source placements and their ordered approach and return witness.

    Args:
        key: Owning mission ID used in validation messages.
        scene: Loaded public ground and route restrictions.
        placement: Current mounted mission target fields.
        npc_id: Current dictionary target NPC.
        loot: Source-only reviewed open defeat definition.
        giver: Already bound acceptance contact.
        recipient: Already bound delivery contact.

    Returns:
        Original grounded opponent coordinates in the reviewed route order.

    Raises:
        ValueError: A source identity, contact, position or route is inconsistent.
    """
    target_point = tuple(float(placement[f"TarPos{axis}0"]) for axis in "XYZ")
    if (
        not scene.require_ground_contact
        or scene.ground is None
        or not scene.supports_public_return
        or not giver
        or not recipient
        or loot.source_return is None
        or int(placement["TarNpcDataID0"]) != npc_id
        or int(placement["TarNpcSceneID0"]) != scene.class_id
        or not valid_position(target_point)
        or target_point in ((0, 0, 0), (-1, -1, -1))
        or int(placement["AceptNpcSceneID"]) != scene.class_id
        or int(placement["ComitNpcSceneID"]) != scene.class_id
        or giver.get("data_id") != int(placement["AceptNpcDataID"])
        or recipient.get("data_id") != int(placement["ComitNpcDataID"])
    ):
        raise ValueError(f"Source defeat requires its current public target and contacts for mission {key}")
    start = tuple(giver["position"])
    report = MissionArea(tuple(recipient["position"]), recipient["radius"])
    if not scene.accepts_entry_position(start, scene.ground_profile):
        raise ValueError(f"Unsupported source defeat giver position for mission {key}")
    positions = []
    for spawn in loot.spawn:
        point = tuple(spawn.position)
        if (
            spawn.scene_class != scene.class_id
            or spawn.npc_data_id != npc_id
            or not scene.ground.on_surface(point)
            or not scene.accepts_entry_position(point, scene.ground_profile)
        ):
            raise ValueError(f"Invalid current source defeat placement for mission {key}")
        start = source_route_end(key, scene, start, spawn.approach, MissionArea(point, 0.5))
        positions.append(point)
    source_route_end(key, scene, start, loot.source_return, report)
    return positions


def spawn_defeat_targets(key, scene, placement, npc_id, attrs, loot, *, giver=None, recipient=None):
    """Register enough distinct grounded private opponents for one objective.

    Args:
        key: Quest ID for diagnostics.
        scene: The scene containing the authored encounter.
        placement: Numeric fields with the mounted objective position.
        npc_id: Mounted NPC data ID of each opponent.
        attrs: NPC level and force.
        loot: Authored defeat counter and either anchored or reviewed source positions.
        giver: Bound contact required only for source positions.
        recipient: Bound return contact required only for source positions.

    Returns:
        Scene with its original actors and the authored opponents.

    Raises:
        ValueError: A spawn is invalid or insufficient for the requested defeat count.
    """
    if len(loot.spawn) * loot.per_defeat < loot.count:
        raise ValueError(f"Insufficient private opponents for mission {key}")
    ids = {actor.server_id for actor in scene.npcs}
    positions = {actor.position for actor in scene.npcs if actor.data_id == npc_id}
    source_positions = None
    if isinstance(loot.spawn[0], SourceSpawn):
        source_positions = checked_source_defeat_positions(key, scene, placement, npc_id, loot, giver, recipient)
    else:
        x, y, z = (float(placement[f"TarPos{axis}0"]) for axis in "XYZ")
        origin = scene.ground.resolve_entry(grounded_objective(key, scene.class_id, (x, y, z), scene.ground))
    additions = []
    for index, spawn in enumerate(loot.spawn):
        if source_positions is not None:
            position = source_positions[index]
        else:
            dx, dz = spawn.offset
            position = scene.ground.resolve_entry((x + dx, origin[1], z + dz))
            if not scene.accepts_move(origin, position):
                raise ValueError(f"Duplicate or unreachable opponent for mission {key}")
        if spawn.server_id in ids or position in positions:
            raise ValueError(f"Duplicate or unreachable opponent for mission {key}")
        ids.add(spawn.server_id)
        positions.add(position)
        additions.append(SceneNpc(spawn.server_id, npc_id, position, int(attrs["Level"]), int(attrs["ForceId"])))
    return replace(scene, npcs=(*scene.npcs, *additions))


def client_route_parent(catalog, configured, key, steps):
    """Validate an explicit linear route to an NPC without crediting its local steps.

    Args:
        catalog: Mounted mission links.
        configured: Missions with server progression.
        key: Server mission reached at the next NPC.
        steps: Ordered client-only mission IDs after the previous server mission.

    Returns:
        The unique previous server mission ID.

    Raises:
        ValueError: A step is missing, ambiguous or has server state.
    """
    error = f"Incompatible client steps for mission {key}"
    if (
        catalog[key][0]
        or len(set(steps)) != len(steps)
        or configured.intersection(steps)
        or any(step not in catalog or not catalog[step][0] for step in steps)
    ):
        raise ValueError(error)
    links = unconditional_predecessors(catalog, [*steps, key], "client steps", server_backed=steps)
    parents = links[steps[0]]
    if (
        len(parents) != 1
        or parents[0] == key
        or parents[0] not in configured
        or any(links[target] != [source] for source, target in zip(steps, [*steps[1:], key], strict=True))
    ):
        raise ValueError(error)
    return parents[0]


def authored_predecessors(catalog, selected, existing, *, active_followups=None):
    """Bind authored rules to unconditional, gated and explicitly selected links.

    Args:
        catalog: Validated source mission links.
        selected: Authored rules indexed by mission ID.
        existing: Previously configured mission IDs.
        active_followups: Automatic successors already validated in the loaded world.

    Returns:
        Predecessor IDs in source order for each selected rule.

    Raises:
        ValueError: A branch, automatic link or admission restriction is incompatible.
    """
    branches = {key: rule.branch for key, rule in selected.items() if rule.branch is not None}
    for key, branch in branches.items():
        action = selected[key].action
        transfer = isinstance(action, Speak) and selected[key].script_id is not None
        admitted = isinstance(action, Copy) and action.copy_scene.allowed_professions == (branch.profession,)
        if not (admitted or transfer) or branch.column.startswith("NextMisID"):
            raise ValueError(f"Profession branch requires matching copy admission or a report exit for mission {key}")
    automatic = {key: rule.automatic_from for key, rule in selected.items() if rule.automatic_from is not None}
    choice_parents = {
        key: rule.choice_prerequisite for key, rule in selected.items() if rule.choice_prerequisite is not None
    }
    choices = {
        key: rule.action.choose_branch.successors
        for key, rule in selected.items()
        if isinstance(rule.action, ChooseBranch)
    }
    declared_children = {child: parent for parent, successors in choices.items() for child in successors}
    if (
        choice_parents != declared_children
        or len(declared_children) != 2 * len(choices)
        or any(
            parent not in catalog
            or catalog[parent][0]
            or catalog[parent][1] != {"NextMisID0": successors[0], "NextMisID1": successors[1]}
            for parent, successors in choices.items()
        )
    ):
        raise ValueError("A mounted choice and its two exclusive successors must be declared together")
    alternatives = {
        key: rule.prerequisite_alternatives
        for key, rule in selected.items()
        if rule.prerequisite_alternatives is not None
    }
    if alternatives.keys() & (branches.keys() | automatic.keys()):
        raise ValueError("An explicit OR condition requires ordinary source links")
    server_backed = {
        key
        for key, rule in selected.items()
        if rule.client_accept is not None or rule.client_copy or rule.client_action or key in automatic
    }
    configured = existing | selected.keys()
    escorts = escort_routes(catalog, {key for key, rule in selected.items() if rule.escort})
    routes = {key: rule.client_steps for key, rule in selected.items() if rule.client_steps}
    automatic_dialogue_routes = {
        key for key in routes.keys() & automatic.keys() if isinstance(selected[key].action, Speak)
    }
    trials = routes.keys() & branches.keys()
    for key in trials:
        if not isinstance(selected[key].action, Copy):
            raise ValueError(f"Only a private trial can combine profession and client steps for mission {key}")
    if (
        routes.keys() & alternatives.keys()
        or (routes.keys() & (automatic.keys() | server_backed)) - automatic_dialogue_routes
    ):
        raise ValueError("Explicit client steps require a manual NPC route or automatic speaking waypoint")
    manual_catalog = catalog.copy()
    siblings = dict(active_followups or {})
    for key, edges in automatic.items():
        siblings.update({edge.mission_id: key for edge in edges if edge.column == "NextMisID1"})
    for previous, key in siblings.items():
        if previous not in catalog:
            continue
        client, links, kind = catalog[previous]
        manual = links.get("NextMisID0")
        if (
            len(links) == 2
            and links.get("NextMisID1") == key
            and manual in selected
            and selected[manual].turn_in_on_interaction
            and not selected[manual].client_action
        ):
            manual_catalog[previous] = client, {"NextMisID0": manual}, kind
    incoming = {key: [] for key in selected}
    incoming.update(
        unconditional_predecessors(
            manual_catalog,
            (
                key
                for key in selected
                if key not in branches
                and key not in automatic
                and key not in escorts
                and key not in alternatives
                and key not in routes
                and key not in choice_parents
            ),
            "mission rule",
            server_backed=server_backed,
        )
    )
    incoming.update({key: [parent] for key, parent in choice_parents.items()})
    for key, (parent, step) in escorts.items():
        if parent not in configured or step in configured:
            raise ValueError(f"Missing survey or competing action for rescue {key}")
        incoming[key] = [parent]
    for key, edges in automatic.items():
        if key in automatic_dialogue_routes:
            continue
        parents = {edge.mission_id for edge in edges}
        if len(parents) != len(edges) or any(
            edge.mission_id not in catalog
            or (catalog[edge.mission_id][0] and edge.mission_id not in server_backed)
            or not edge.column.startswith("NextMisID")
            or catalog[edge.mission_id][1].get(edge.column) != key
            for edge in edges
        ):
            raise ValueError(f"Incompatible automatic predecessor for mission {key}")
        incoming[key] = sorted(parents)
    for previous, (client, links, _) in catalog.items():
        for column, key in links.items():
            if key in alternatives:
                if column != "NextMisID0" or len(links) != 1:
                    raise ValueError(f"Incompatible alternative prerequisite from {previous} to mission {key}")
                incoming[key].append(previous)
            elif key in branches and key not in trials:
                declared = branches[key].column
                slots = {name for name, child in links.items() if child == key}
                if (client and previous not in server_backed) or declared not in slots or not profession_column(slots):
                    raise ValueError(f"Incompatible profession branch from {previous} to mission {key}")
                if column == declared:
                    incoming[key].append(previous)
    for key, steps in routes.items():
        if key in trials:
            parent, column, actual = training_route(catalog, key)
            if (
                column != branches[key].column
                or actual != steps
                or configured.intersection(steps)
                or parent not in configured
            ):
                raise ValueError(f"Incompatible training steps for mission {key}")
            incoming[key] = [parent]
            continue
        parent = client_route_parent(catalog, configured, key, steps)
        if key in automatic_dialogue_routes:
            edges = automatic[key]
            if (
                len(steps) != 1
                or len(edges) != 1
                or edges[0].mission_id != parent
                or not edges[0].column.startswith("NextMisID")
                or catalog[parent][1].get(edges[0].column) != steps[0]
            ):
                raise ValueError(f"Incompatible automatic client step for mission {key}")
        incoming[key] = [parent]
    for key, declared in alternatives.items():
        if len(set(declared)) != len(declared) or set(incoming[key]) != set(declared):
            raise ValueError(f"Incomplete or incompatible OR prerequisites for mission {key}")
        active = configured.intersection(declared)
        if not active or any(catalog[parent][0] and parent not in server_backed for parent in active):
            raise ValueError(f"No compatible configured OR route for mission {key}")
        incoming[key] = sorted(active)
    for key, rule in selected.items():
        local = rule.local_parents
        if local:
            if incoming[key] or rule.mission_id != key:
                raise ValueError(f"Local prerequisites require a specific mission without catalog links: {key}")
            active = [parent for parent in local if parent in configured]
            if (
                key in local
                or not active
                or any(parent not in configured and (parent not in catalog or catalog[parent][0]) for parent in local)
            ):
                raise ValueError(f"Invalid or missing local prerequisite for mission {key}")
            incoming[key] = active
        excluded = set(rule.excluded_missions or ())
        if isinstance(rule.action, Copy):
            excluded.update(rule.action.copy_scene.excluded_missions)
        if (
            key in excluded
            or excluded.intersection(local or alternatives.get(key, incoming[key]))
            or any(other not in configured and other not in catalog for other in excluded)
        ):
            raise ValueError(f"Invalid excluded missions for mission {key}")
    alternatives = {
        key: incoming[key]
        for key, rule in selected.items()
        if rule.prerequisite_alternatives or rule.prerequisite_any_of
    }
    if not alternatives:
        return incoming
    ordered = linearize_prerequisites(incoming, alternatives, existing=existing)
    return {key: list(parents) for key, parents in ordered.items()}


def bind_underwater_copy(key, rule, placement, scenes, professions):
    """Resolve a single underwater objective through ordinary scripted copy admission.

    Args:
        key: Selected mission identifier.
        rule: Authored radius, timer and expected script.
        placement: Numeric target from the mounted mission table.
        scenes: Configured locations with loaded terrain.
        professions: Careers reachable through preceding missions.

    Returns:
        An ordinary copy rule with a checked underwater interaction.

    Raises:
        ValueError: The target or route cannot support this activity.
    """
    scene = scenes.get(int(placement["TarNpcSceneID0"]))
    point = [float(placement[f"TarPos{axis}0"]) for axis in "XYZ"]
    if (
        not professions
        or rule.script_id is None
        or rule.mounted_target_scene is not None
        or rule.return_point is not None
        or rule.client_copy
        or rule.client_accept
        or int(placement["TarNpcDataID0"]) > 0
        or scene is None
        or not scene.allow_pole_swim
        or scene.ground is None
        or not scene.ground.in_water(point)
        or not scene.accepts_entry_position(tuple(point), scene.ground_profile)
    ):
        raise ValueError(f"Invalid submerged interaction for mission {key}")
    action = Copy.model_validate(
        {
            "copy_scene": {
                "scene_class": scene.class_id,
                "min_level": 1,
                "professions": sorted(professions),
                "excluded_missions": [],
                "enter_on_accept": False,
                "time_limit_seconds": rule.action.time_limit_seconds,
                "events": [{"interaction": {"position": point, "radius": rule.action.submerged_radius}}],
            }
        }
    )
    return rule.model_copy(update={"action": action, "return_point": "giver"})


def private_walk_shape(row, *, automatic=False):
    """Recognize a contactless private walk with a single grounded target.

    Args:
        row: Merged mounted mission, placement and trigger fields.
        automatic: Require a plain automatic follow-up without independent scripts or events.

    Returns:
        Whether the objective has no competing acceptance, report or secondary action.
    """
    target = tuple(float(row[f"TarPos{axis}0"]) for axis in "XYZ")
    return (
        row["AutoAccept"] == str(int(automatic))
        and (
            not automatic
            or (row["IsCanAbandon"] == "0" and all(int(row[field]) <= 0 for field in ("ScriptID", "EventTriggerID")))
        )
        and row["AutoAcceptTrigerType"] == "1"
        and row["AutoComit"] == "1"
        and int(row["TarNpcSceneID0"]) > 0
        and int(row["TarNpcDataID0"]) == -1
        and all(math.isfinite(value) for value in target)
        and target not in ((-1, -1, -1), (0, 0, 0))
        and not any(int(row[field]) for field in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"))
        and not any(int(row[field]) > 0 for field in ("LogicID1", "LogicID2"))
        and all(
            float(row[prefix + suffix]) == -1
            for prefix in ("Acept", "Comit")
            for suffix in ("NpcDataID", "NpcSceneID", "PosX", "PosY", "PosZ")
        )
    )


def validate_walk_source(root, key, parent, placement, rule):
    """Check the entry script once and allow plain follow-ups in the same instance.

    Args:
        root: Mounted numeric tables.
        key: ID of the proposed walk.
        parent: Confirmed arrival or prior walking rule.
        placement: Numeric target fields.
        rule: Authored manual acceptance policy.

    Raises:
        ValueError: The arrival, controller or prior walking stage is incompatible.
    """
    destination = int(placement["TarNpcSceneID0"])
    if parent["action"].get("arrival_scene") == destination:
        row = localized_rows(root, "SceneClass", {destination}, ("CopySceneID",))[destination]
        copy_id = int(row["CopySceneID"])
        script = localized_rows(root, "CopyScene", {copy_id}, ("ScriptID",))[copy_id]
        if rule.event_id == key and rule.script_id == int(script["ScriptID"]):
            return
    elif (
        parent.get("turn_in_on_move")
        and parent["scene_class"] == destination
        and not rule.event_id
        and not rule.script_id
    ):
        return
    raise ValueError(f"Missing private walk controller or predecessor for mission {key}")


def validate_portal_scene(root, key, scenes, source_id, destination_id):
    """Check that registered profiles retain the mounted portal destination and public exit.

    Args:
        root: Mounted numeric resource directory.
        key: Portal mission ID.
        scenes: Registered scene profiles.
        source_id: Mounted public portal source.
        destination_id: Selected private arrival scene.

    Raises:
        ValueError: A profile differs from the checked mounted arrival.
    """
    source = scenes.get(source_id)
    destination = scenes.get(destination_id)
    row = localized_rows(
        root,
        "SceneClass",
        {destination_id},
        ("Type", "CopySceneID", "SourceSceneClass", "Entry_x", "Entry_y", "Entry_z"),
    )[destination_id]
    entry = tuple(float(row[f"Entry_{axis}"]) for axis in "xyz")
    if (
        source is None
        or source.arrival_only
        or not source.supports_public_return
        or not source.require_ground_contact
        or destination is None
        or not destination.arrival_only
        or not destination.require_ground_contact
        or destination.exit_to != source_id
        or destination.npcs
        or destination.mission_portals
        or int(row["Type"]) != 2
        or int(row["CopySceneID"]) <= 0
        or int(row["SourceSceneClass"]) != -1
        or tuple(destination.spawn) != entry
        or not destination.accepts_entry_position(entry, destination.ground_profile)
        or not source.accepts_entry_position(destination.exit_position or source.spawn, source.ground_profile)
    ):
        raise ValueError(f"Missing checked portal arrival scene for mission {key}")


def validate_mounted_arrival(root, key, placement, scenes, city, destination_id, *, pickup_departure=False):
    """Check a shared travel destination against its mounted source and scene entry.

    The source NPC can also appear in the delivery columns for an automatic
    turn-in. Its original location must agree with the acceptance contact.
    The destination's scene entry is authoritative for a map arrival objective.
    An explicitly placed pickup departure may instead use its matching mounted
    target coordinates in the destination.

    Args:
        root: Mounted resource directory.
        key: Quest ID used in diagnostics.
        placement: Numeric source and target scene references.
        scenes: All registered scene profiles.
        city: Source scene containing the acceptance NPC.
        destination_id: Selected arrival scene from the author rule.
        pickup_departure: Check a pickup area with its own city-specific copy and return.

    Raises:
        ValueError: The destination, automatic turn-in contact or entry is inconsistent.
    """
    delivery_actor = int(placement["ComitNpcDataID"])
    delivery_position = tuple(float(placement[f"ComitPos{axis}"]) for axis in "XYZ")
    source_position = tuple(float(placement[f"AceptPos{axis}"]) for axis in "XYZ")
    if (
        city == destination_id
        or int(placement["TarNpcSceneID0"]) != destination_id
        or int(placement["ComitNpcSceneID"]) != (-1 if pickup_departure else destination_id)
        or int(placement["TarNpcDataID0"]) > 0
        or (
            delivery_actor > 0
            and (delivery_actor != int(placement["AceptNpcDataID"]) or delivery_position != source_position)
        )
        or (delivery_actor <= 0 and delivery_position != (-1, -1, -1))
    ):
        raise ValueError(f"Incompatible mounted arrival references for mission {key}")
    destination = scenes.get(destination_id)
    row = localized_rows(
        root,
        "SceneClass",
        {destination_id},
        ("Type", "CopySceneID", "SourceSceneClass", "Entry_x", "Entry_y", "Entry_z"),
    )[destination_id]
    entry = tuple(float(row[f"Entry_{axis}"]) for axis in "xyz")
    if pickup_departure and destination and destination.ground is not None:
        if tuple(destination.spawn) == source_position:
            try:
                entry = private_arrival_point(destination.ground, entry, destination_id)
            except ValueError:
                entry = None
            if entry != source_position:
                entry = private_departure_point(root, key, city, destination_id, destination.ground)
        else:
            entry = private_arrival_point(destination.ground, entry, destination_id)
    if (
        int(row["Type"]) != 2
        or int(row["CopySceneID"]) <= 0
        or int(row["SourceSceneClass"]) != (city if pickup_departure else -1)
        or destination is None
        or (pickup_departure and destination.exit_to != city)
        or not destination.arrival_only
        or not destination.require_ground_contact
        or tuple(destination.spawn) != entry
        or not destination.accepts_entry_position(entry, destination.ground_profile)
    ):
        raise ValueError(f"Missing checked shared arrival entry for mission {key}")


def validate_copy_route(root, key, placement, scenes, city, copy, rule):
    """Check a declared copy against its mounted destination and registered ground.

    Args:
        root: Mounted resource directory.
        key: Quest ID used in diagnostics.
        placement: Numeric fields with source and objective scene references.
        scenes: Registered scenes by class ID.
        city: Mission giver and delivery scene.
        copy: Existing typed copy objective and admission fields.
        rule: Authored target hint and source of the arrival coordinates.

    Raises:
        ValueError: The destination, return location or battle layout is incompatible.
    """
    if not copy.defeat_targets and not copy.events:
        raise ValueError(f"Copy requires an authored completion objective for mission {key}")
    destination = scenes.get(copy.scene_class)
    expected_target = copy.scene_class if rule.mounted_target_scene is None else rule.mounted_target_scene
    if int(placement["TarNpcSceneID0"]) != expected_target or destination is None:
        raise ValueError(f"Missing configured copy destination for mission {key}")
    row = localized_rows(
        root,
        "SceneClass",
        {copy.scene_class},
        ("Type", "CopySceneID", "SourceSceneClass", "Entry_x", "Entry_y", "Entry_z"),
    )[copy.scene_class]
    if int(row["Type"]) != 2 or int(row["CopySceneID"]) <= 0 or int(row["SourceSceneClass"]) != city:
        raise ValueError(f"Incompatible mounted copy route for mission {key}")
    source = scenes[city]
    if (
        destination.exit_to != city
        or not source.require_ground_contact
        or not destination.require_ground_contact
        or copy.return_position is None
        or not source.accepts_saved_position(copy.return_position, source.ground_profile)
    ):
        raise ValueError(f"Copy requires checked source, destination and return point for mission {key}")
    arrival = (
        destination.spawn if rule.entry_source == "scene" else tuple(float(row[f"Entry_{axis}"]) for axis in "xyz")
    )
    try:
        resolved = destination.ground.resolve_entry(arrival)
    except ValueError:
        if rule.entry_source == "scene":
            raise
        x, _, z = arrival
        heights = set(destination.ground.surfaces_at(x, z))
        if len(heights) != 1:
            raise
        resolved = destination.ground.resolve_entry((x, heights.pop(), z))
    if tuple(destination.spawn) != resolved:
        raise ValueError(f"Copy spawn does not match mounted arrival for mission {key}")
    if copy.defeat_targets is not None and set(copy.defeat_targets) - {actor.server_id for actor in destination.npcs}:
        raise ValueError(f"Copy defeat target is not registered for mission {key}")
