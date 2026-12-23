"""Derive mission dependencies from catalog links and narrowly scoped local settings."""

import re
from collections import defaultdict
from dataclasses import dataclass, field, replace
from graphlib import CycleError, TopologicalSorter
from typing import Literal

from compile_quest_balance import Offer
from inspect_missing_missions import client_routes
from pydantic import Field, model_validator

from pwm.config.base import Model, Name
from pwm.config.mission_access import MissionAccess
from pwm.config.mission_catalog import (
    linearize_prerequisites,
    localized_rows,
    positive_closure,
    predecessor_links,
    profession_column,
)
from pwm.config.mission_choices import mounted_choice_routes
from pwm.config.mission_dialogues import (
    additional_conversation_checks,
    dialogue_event_npcs,
    dialogue_line_speakers,
    review_dialogue_events,
    review_manual_dialogues,
    reviewed_dialogue_npcs,
)
from pwm.config.mission_escorts import escort_routes
from pwm.config.mission_pickups import PickupAction
from pwm.config.mission_rules import (
    CATALOG_TURN_IN_DIALOGUE_TYPES,
    PickupCounts,
    review_catalog_turn_in_dialogues,
    review_story_entries,
    story_entry_access,
    travels_with_reporter,
)
from pwm.config.mission_training import training_route, training_script
from pwm.config.open_defeats import OpenDefeatPolicy
from pwm.config.profile_fields import Count, Id, IdKey
from pwm.config.quests import DistinctIds, DistinctMissionIds, Instance

BRANCH = re.compile(r"Next([A-Za-z]+)MisID[0-9]+")
LOCAL_FIELDS = {
    "escort",
    "portal_entry",
    "area_action",
    "accept_in_arrival",
    "prerequisite_id",
    "turn_in_trigger",
    "prerequisite_any_of",
    "excluded_missions",
    "copy_scene",
    "entry_source",
    "return_point",
    "mounted_target_scene",
    "client_accept",
    "move_recipient",
    "accept_at_report",
    "refinement_prerequisite",
    "story_entry",
    "grounded_if_unspecified",
    "letter_portal_id",
    "temporary_report",
}


class Practice(Model):
    """Provide only the local combat rules missing from a mounted training route."""

    min_level: Id
    defeat_targets: DistinctIds = Field(min_length=1)


class Admissions(Model):
    """Supply only verified roots, missing gate data and unrecognized branch names."""

    transfer_after_report: bool = False
    travel_with_reporter: bool = False
    report_only_dialogues: bool = False
    manual_report_types: list[Literal[2, 3, 5, 12]] = Field(default_factory=list)
    profession_report_entries: bool = False
    personal_level_reports: bool = False
    ground_stationary_letters: bool = False
    independent: DistinctMissionIds = Field(default_factory=list)
    dialogue_family: bool = False
    dialogue_events: DistinctMissionIds = Field(default_factory=list)
    reviewed_dialogues: DistinctMissionIds = Field(default_factory=list)
    choices: DistinctMissionIds = Field(default_factory=list)
    catalog_completion_family: bool = False
    catalog_turn_in_triggers: dict[IdKey, Id] = Field(default_factory=dict)
    professions: dict[Name, Count] = Field(default_factory=dict)
    conditions: dict[IdKey, Offer] = Field(default_factory=dict)
    pickups: dict[IdKey, PickupCounts] = Field(default_factory=dict)
    pickup_actions: dict[IdKey, PickupAction] = Field(default_factory=dict)
    practice: dict[IdKey, Practice] = Field(default_factory=dict)
    open_defeats: OpenDefeatPolicy | None = None

    @model_validator(mode="after")
    def consistent_pickup_actions(self):
        """Require a separately approved pickup for every explicit local action."""
        if self.pickup_actions.keys() - self.pickups.keys():
            raise ValueError("A local pickup action requires approved pickup counts")
        return self

    def remaining(self, offers):
        """Reapply approvals to a previous batch only if already active gates agree.

        Args:
            offers: Existing plan entries keyed by decimal ID strings.

        Returns:
            Remaining approvals and conditions for unassigned jobs.

        Raises:
            ValueError: A prior offer would silently change its admission requirements.
        """
        roots = []
        for key in self.independent:
            if current := offers.get(str(key)):
                if not (current.open_at_npc or current.open_at_delivery):
                    raise ValueError(f"Standalone approval conflicts with existing mission {key}")
            else:
                roots.append(key)
        conditions = {}
        for key, gate in self.conditions.items():
            if current := offers.get(key):
                if gate.model_fields_set - (
                    LOCAL_FIELDS | ({"client_steps"} if gate.refinement_prerequisite else set())
                ) or any(getattr(current, name) != getattr(gate, name) for name in gate.model_fields_set):
                    raise ValueError(f"Local condition conflicts with existing mission {key}")
            else:
                conditions[key] = gate
        practice = {}
        for key, gate in self.practice.items():
            current = offers.get(key)
            if current is None:
                practice[key] = gate
            elif not (
                current.copy_scene
                and current.client_steps
                and current.branch
                and current.copy_scene.min_level == gate.min_level
                and current.copy_scene.defeat_targets == gate.defeat_targets
            ):
                raise ValueError(f"Local practice conflicts with existing mission {key}")
        pickups = self.pickups.copy()
        pickup_actions = self.pickup_actions.copy()
        for current in offers.values():
            for step in current.client_steps or ():
                if str(step) in pickups and pickups.pop(str(step)) != current.pickup_counts:
                    raise ValueError(f"Local pickup count conflicts with active client step {step}")
                if str(step) in pickup_actions and pickup_actions.pop(str(step)) != current.pickup_action:
                    raise ValueError(f"Local pickup action conflicts with active client step {step}")
        dialogues = []
        for key in self.dialogue_events:
            current = offers.get(str(key))
            if current is None:
                dialogues.append(key)
            elif not (
                current.dialogue
                and current.dialogue_event
                and current.event_id == key
                and not current.model_fields_set
                - {"dialogue", "dialogue_event", "event_id", "correct_contact_height", "prerequisite_alternatives"}
            ):
                raise ValueError(f"Local dialogue approval conflicts with existing mission {key}")
        reviewed = []
        for key in self.reviewed_dialogues:
            current = offers.get(str(key))
            if current is None:
                reviewed.append(key)
            elif not (
                current.reviewed_dialogue
                and current.dialogue
                and not current.model_fields_set - {"reviewed_dialogue", "dialogue", "correct_contact_height"}
            ):
                raise ValueError(f"Reviewed dialogue approval conflicts with existing mission {key}")
        choices = []
        for key in self.choices:
            current = offers.get(str(key))
            if current is None:
                choices.append(key)
            elif not current.choose_branch or any(
                (child := offers.get(str(child_id))) is None or child.choice_prerequisite != key
                for child_id in current.choose_branch.successors
            ):
                raise ValueError(f"Local choice approval conflicts with existing mission {key}")
        catalog_triggers = {}
        for key, parent in self.catalog_turn_in_triggers.items():
            current = offers.get(key)
            if current is None:
                catalog_triggers[key] = parent
            elif not (
                current.turn_in_trigger == 3
                and len(current.automatic_from or ()) == 1
                and current.automatic_from[0].mission_id == parent
                and current.automatic_from[0].column == "NextMisID0"
            ):
                raise ValueError(f"Catalog completion approval conflicts with existing mission {key}")
        if self.open_defeats is not None:
            for key, pair in self.open_defeats.mission_types.items():
                event_id = int(key) if pair == [2, 6] or int(key) in self.open_defeats.self_event_missions else None
                if (current := offers.get(key)) is not None and (
                    current.open_defeat_type != pair
                    or current.open_defeat_hp != self.open_defeats.hp
                    or current.event_id != event_id
                ):
                    raise ValueError(f"Open defeat approval conflicts with existing mission {key}")
        return self.model_copy(
            update={
                "pickups": pickups,
                "pickup_actions": pickup_actions,
                "independent": roots,
                "conditions": conditions,
                "practice": practice,
                "dialogue_events": dialogues,
                "reviewed_dialogues": reviewed,
                "choices": choices,
                "catalog_turn_in_triggers": catalog_triggers,
            }
        )


@dataclass(frozen=True)
class Route:
    """Describe a proposed dependency separately from its objective and terrain checks."""

    source: str
    parents: tuple[int, ...] = ()
    fields: dict = field(default_factory=dict)
    blocked: str | None = None
    automatic_sibling: int | None = None


def profession_columns(root, catalog, fallback):
    """Match branch tokens to consistent profession identifiers across mounted languages.

    Args:
        root: Mounted resource root, if available.
        catalog: Mission links by source.
        fallback: Confirmed local mapping for a missing token.

    Returns:
        Exact mounted column names mapped to their profession IDs.

    Raises:
        ValueError: A mapping is ambiguous, stale or conflicts with mounted data.
    """
    columns = {name for _, links, _ in catalog.values() for name in links if BRANCH.fullmatch(name)}
    if fallback.keys() - columns:
        raise ValueError("Profession settings require mounted profession columns")
    names = {}
    if root and columns:
        icons = localized_rows(
            root, "ProfessionConfig_Resource", None, ("KnapsackIcon", "RoleIconSelect"), optional=True
        )
        for key, row in icons.items():
            tokens = {text.rsplit("_", 1)[-1].casefold() for text in row.values()}
            if len(tokens) != 1:
                continue
            token = tokens.pop()
            if token and names.setdefault(token, key) != key:
                raise ValueError("Ambiguous mounted profession name")
    result = dict(fallback)
    for column in columns:
        token = BRANCH.fullmatch(column)[1].casefold()
        if token in names and result.setdefault(column, names[token]) != names[token]:
            raise ValueError(f"Local profession conflicts with mounted column {column}")
    return result


def catalog_route(key, edges, catalog, bridge, professions, row):
    """Preserve the exact route to a server objective, including client-only segments.

    Args:
        key: Destination mission ID.
        edges: All incoming columns by source mission.
        catalog: Complete mission links.
        bridge: Verified unique client segment, if any.
        professions: Profession ID by mounted branch column.
        row: Destination acceptance and trigger settings.

    Returns:
        Validated dependency fields or the reason the source is ambiguous.
    """
    parents = tuple(sorted(edges))
    automatic = row["AutoAccept"] == "1"
    if automatic and row["AutoAcceptTrigerType"] != "1":
        return Route("trigger", parents, blocked="trigger")
    if not parents:
        return Route("root", blocked="missing_automatic_parent" if automatic else None)
    if bridge:
        parent = bridge["parent"]
        fields = {"client_steps": bridge["client_steps"]}
        if automatic:
            if len(bridge["client_steps"]) != 1:
                return Route("client_steps", (parent,), fields, "automatic_client_steps")
            fields["automatic_from"] = [{"mission_id": parent, "column": "NextMisID0"}]
        return Route("client_steps", (parent,), fields)
    if any(catalog[parent][0] for parent in parents):
        return Route("client_steps", parents, blocked="ambiguous_client_route")
    columns = {name for names in edges.values() for name in names}
    if automatic:
        if any(len(names) != 1 for names in edges.values()) or not all(c.startswith("NextMisID") for c in columns):
            return Route("automatic", parents, blocked="ambiguous_automatic")
        links = [{"mission_id": parent, "column": edges[parent][0]} for parent in parents]
        return Route("automatic", parents, {"automatic_from": links})
    if column := profession_column(columns):
        if not professions.keys() >= columns:
            return Route("profession", parents, blocked="missing_profession")
        if len({professions[name] for name in columns}) != 1 or any(column not in slots for slots in edges.values()):
            return Route("profession", parents, blocked="ambiguous_profession")
        return Route("profession", parents, {"branch": {"column": column, "profession": professions[column]}})
    if len(parents) == 1 and row.get("AutoComit") == "1" and catalog[key][2] == (2, 3):
        links = catalog[parents[0]][1]
        if set(links) == {"NextMisID0", "NextMisID1"} and links["NextMisID0"] == key != links["NextMisID1"]:
            return Route("split", parents, {"turn_in_on_interaction": True}, automatic_sibling=links["NextMisID1"])
    if any(catalog[parent][1] != {"NextMisID0": key} for parent in parents):
        return Route("conditional", parents, blocked="conditional_link")
    if len(parents) > 1:
        return Route("alternatives", parents, {"prerequisite_alternatives": list(parents)})
    return Route("direct", parents)


def profession_report_entry(node, row, gate):
    """Recognize a first-level, profession-bound side report with no giver.

    Args:
        node: Current mounted mission, successor columns and type pair.
        row: Mounted contacts and acceptance mode.
        gate: Validated access constraint from the authored balance.

    Returns:
        Whether a manual report may be proposed for normal route validation.
    """
    return bool(
        gate
        and gate.keys() == {"professions", "min_level"}
        and gate["min_level"] == 1
        and gate["professions"]
        and not node[0]
        and node[2] == (4, 3)
        and row["AutoAccept"] == "0"
        and row["AutoComit"] == "0"
        and row["AutoAcceptTrigerType"] in ("0", "1")
        and int(row["AceptNpcDataID"]) == -1
        and int(row["ComitNpcDataID"]) > 0
        and all(int(row[key]) in (-1, 0) for key in ("ScriptID", "EventTriggerID"))
    )


def resolve_routes(
    catalog,
    rows,
    policy,
    configured,
    *,
    root=None,
    steps=None,
    letters=frozenset(),
    report_only_dialogues=frozenset(),
    access=None,
    personal_levels=frozenset(),
    dialogues=frozenset(),
):
    """Add missing local constraints without overriding catalog conditions.

    Args:
        catalog: Complete mounted links including client-only steps.
        rows: Pending server mission rows with trigger data.
        policy: Operator approvals and missing conditions.
        configured: Server missions already present.
        root: Optional mounted profession data.
        steps: Mounted numeric rows for checking intermediate client actions.
        letters: Reviewed self-dialogue objectives with checked trigger 11.
        report_only_dialogues: Verified report contacts selected by the respective local family policy.
        access: Explicit author access conditions by decimal mission ID.
        personal_levels: Verified contact-free level reports selected by the local family policy.
        dialogues: Pending authored speaking objectives eligible for common-family review.

    Returns:
        One route for every pending server mission.

    Raises:
        ValueError: A local approval bypasses a dependency or names an unknown mission.
    """
    incoming = predecessor_links(catalog, rows)
    if report_only_dialogues - rows.keys() or any(
        not (
            policy.report_only_dialogues
            if rows[key]["AutoAccept"] == "1"
            else catalog[key][2][0] in policy.manual_report_types
        )
        for key in report_only_dialogues
    ):
        raise ValueError("Report-only dialogue approvals require the opted-in pending family")
    if personal_levels - rows.keys() or (personal_levels and not policy.personal_level_reports):
        raise ValueError("Personal level approvals require the opted-in pending family")
    roots = set(policy.independent)
    if any(key not in rows or incoming[key] for key in roots):
        raise ValueError("Standalone approvals require unlinked, pending catalog entries")
    if set(map(int, policy.conditions.keys() | policy.practice.keys())) - rows.keys():
        raise ValueError("Local conditions require pending catalog entries")
    dialogue_ids = set(policy.dialogue_events)
    if dialogue_ids - rows.keys() or dialogue_ids.intersection(roots | set(map(int, policy.practice))):
        raise ValueError("Dialogue approvals require pending, catalog-linked missions")
    if dialogue_ids and root is None:
        raise ValueError("Dialogue approvals require mounted catalog evidence")
    dialogue_rejections = review_dialogue_events(root, catalog, rows, dialogue_ids)
    choice_ids = set(policy.choices)
    if choice_ids - rows.keys() or choice_ids & (roots | dialogue_ids) or (choice_ids and root is None):
        raise ValueError("Choice approvals require linked pending missions and mounted menu evidence")
    verified_choices = mounted_choice_routes(root, catalog, rows, choice_ids)
    chosen_successors = {child: key for key, successors in verified_choices.items() for child in successors}
    approved_triggers = {int(key): parent for key, parent in policy.catalog_turn_in_triggers.items()}
    if approved_triggers.keys() - rows.keys() or approved_triggers.keys() & (
        roots | dialogue_ids | choice_ids | set(map(int, policy.conditions.keys() | policy.practice.keys()))
    ):
        raise ValueError("Catalog completion approvals require pending, exclusively selected missions")
    if approved_triggers and root is None:
        raise ValueError("Catalog completion approvals require mounted catalog evidence")
    if policy.catalog_completion_family:
        if root is None:
            raise ValueError("Catalog completion family requires mounted catalog evidence")
        explicit = (
            roots
            | dialogue_ids
            | choice_ids
            | set(policy.reviewed_dialogues)
            | chosen_successors.keys()
            | set(map(int, policy.conditions.keys() | policy.practice.keys()))
            | letters
            | report_only_dialogues
            | personal_levels
        )
        for key in rows.keys() - explicit - approved_triggers.keys():
            if (
                catalog[key][2] not in CATALOG_TURN_IN_DIALOGUE_TYPES
                or rows[key]["AutoAccept"] != "1"
                or rows[key]["AutoAcceptTrigerType"] != "3"
            ):
                continue
            if len(incoming[key]) == 1:
                parent = next(iter(incoming[key]))
                if not catalog[parent][0] and catalog[parent][1] == {"NextMisID0": key}:
                    approved_triggers[key] = parent
    trigger_rejections = review_catalog_turn_in_dialogues(root, catalog, rows, approved_triggers)
    reviewed_ids = set(policy.reviewed_dialogues)
    if (
        reviewed_ids - rows.keys()
        or reviewed_ids
        & (
            roots
            | dialogue_ids
            | choice_ids
            | chosen_successors.keys()
            | approved_triggers.keys()
            | set(map(int, policy.conditions.keys() | policy.practice.keys()))
        )
        or (reviewed_ids and root is None)
    ):
        raise ValueError("Reviewed dialogue approvals require exclusively selected pending mounted missions")
    reviewed_rejections = review_manual_dialogues(root, catalog, rows, reviewed_ids)
    if policy.dialogue_family:
        if root is None:
            raise ValueError("Dialogue family requires mounted catalog evidence")
        reserved = (
            roots
            | dialogue_ids
            | reviewed_ids
            | choice_ids
            | chosen_successors.keys()
            | approved_triggers.keys()
            | set(map(int, policy.conditions.keys() | policy.practice.keys()))
            | letters
            | report_only_dialogues
            | personal_levels
        )
        candidates = set(dialogues) & rows.keys() - reserved
        direct = {
            key
            for key in candidates
            if len(incoming[key]) == 1
            and (parent := next(iter(incoming[key]))) != key
            and not catalog[parent][0]
            and catalog[parent][1] == {"NextMisID0": key}
        }
        event_contacts = {
            key: npcs for key in direct if (npcs := dialogue_event_npcs(key, catalog[key], rows[key])) is not None
        }
        event_ok = event_contacts.keys() - review_dialogue_events(root, catalog, rows, event_contacts).keys()
        event_ok -= additional_conversation_checks(root, catalog, {key: event_contacts[key] for key in event_ok}).keys()
        dialogue_ids.update(dialogue_line_speakers(root, {key: event_contacts[key] for key in event_ok}))
        ordinary = {key for key in direct if reviewed_dialogue_npcs(catalog[key], rows[key]) is not None}
        reviewed_ids.update(ordinary - review_manual_dialogues(root, catalog, rows, ordinary).keys())
    story_ids = {int(key) for key, offer in policy.conditions.items() if offer.story_entry}
    if story_ids and root is None:
        raise ValueError("Story entries require mounted catalog evidence")
    story_rejections = review_story_entries(root, catalog, rows, story_ids)
    server = set(configured) | rows.keys()
    bridges = client_routes(catalog, server, rows)
    if any(
        int(key) not in catalog or not catalog[int(key)][0] or catalog[int(key)][2] not in ((2, 9), (3, 9), (4, 9))
        for key in policy.pickups
    ):
        raise ValueError("Local pickup counts require a mounted client collection step")
    professions = profession_columns(root, catalog, policy.professions)
    escorts = escort_routes(catalog, {int(k) for k, v in policy.conditions.items() if v.escort})
    routes, auto_targets = {}, defaultdict(set)
    for key in sorted(rows):
        route = catalog_route(key, incoming[key], catalog, bridges.get(key), professions, rows[key])
        if key in approved_triggers:
            if key in trigger_rejections:
                route = replace(route, blocked=trigger_rejections[key])
            else:
                parent = approved_triggers[key]
                route = Route(
                    "catalog_turn_in_trigger",
                    (parent,),
                    {
                        "automatic_from": [{"mission_id": parent, "column": "NextMisID0"}],
                        "turn_in_trigger": 3,
                    },
                )
        if (
            policy.travel_with_reporter
            and route.source == "direct"
            and len(route.parents) == 1
            and not route.blocked
            and travels_with_reporter(catalog[key][2], rows[key])
        ):
            route = replace(route, fields=route.fields | {"public_transfer": True})
        if (
            policy.transfer_after_report
            and route.source == "profession"
            and not route.blocked
            and len(route.parents) == 1
            and catalog[route.parents[0]][2] == (2, 5)
            and catalog[key][2] == (2, 3)
            and steps is not None
            and int(rows[key]["ScriptID"]) > 0
            and steps[route.parents[0]]["ScriptID"] == rows[key]["ScriptID"]
        ):
            route = replace(route, fields=route.fields | {"script_id": int(rows[key]["ScriptID"])})
        settings = policy.conditions.get(str(key))
        if key in letters and settings and settings.model_fields_set == {"prerequisite_id"}:
            settings = Offer(prerequisite_id=settings.prerequisite_id, turn_in_trigger=11)
        if key in letters and len(incoming[key]) == 1:
            parent = next(iter(incoming[key]))
            if not catalog[parent][0] and catalog[parent][1] == {"NextMisID0": key}:
                route = Route(
                    "catalog_letter",
                    (parent,),
                    {"automatic_from": [{"mission_id": parent, "column": "NextMisID0"}], "turn_in_trigger": 11},
                )
        if practice := policy.practice.get(str(key)):
            if settings or steps is None or key in roots:
                raise ValueError(f"Practice requires an exclusive catalog route for mission {key}")
            try:
                parent, column, sequence = training_route(catalog, key)
                script = training_script(steps, key, sequence)
                profession = professions.get(column)
                siblings = catalog[parent][1]
                if profession is None or not all(BRANCH.fullmatch(name) for name in siblings):
                    raise ValueError("training_profession")
                battle = Instance(
                    scene_class=int(rows[key]["TarNpcSceneID0"]),
                    profession=profession,
                    min_level=practice.min_level,
                    defeat_targets=practice.defeat_targets,
                    excluded_missions=sorted(set(siblings.values()) - {sequence[0]}),
                )
            except ValueError:
                route = replace(route, blocked="training_condition")
            else:
                route = Route(
                    "training",
                    (parent,),
                    {
                        "copy_scene": battle.model_dump(exclude_defaults=True),
                        "return_point": "delivery",
                        "client_steps": sequence,
                        "script_id": script,
                        "branch": {"column": column, "profession": profession},
                    },
                )
        elif settings and (settings.portal_entry or settings.area_action):
            sequence = route.fields.get("client_steps", ())
            if (
                not settings.portal_entry
                or settings.model_fields_set - {"portal_entry", "area_action"}
                or route.source != ("client_steps" if settings.area_action else "direct")
                or route.blocked
                or route.fields.keys() - {"client_steps"}
                or len(route.parents) != 1
                or len(sequence) != int(settings.area_action)
                or any(catalog[step][2] != (3, 14) for step in sequence)
            ):
                raise ValueError(f"A manual portal requires a single checked route for mission {key}")
        elif route.source == "client_steps" and any(
            catalog[step][2][1] == 9 for step in route.fields.get("client_steps", ())
        ):
            sequence = route.fields["client_steps"]
            if len(sequence) != 1 or not (counts := policy.pickups.get(str(sequence[0]))):
                route = replace(route, blocked="pickup_counts")
            else:
                fields = route.fields | {"pickup_counts": counts}
                if action := policy.pickup_actions.get(str(sequence[0])):
                    fields["pickup_action"] = action.model_dump(exclude_none=True)
                route = replace(route, fields=fields)
        elif steps is not None and any(
            int(steps[step].get(field, "0")) > 0
            for step in route.fields.get("client_steps", ())
            for field in ("LogicID1", "LogicID2", "ScriptID", "EventTriggerID", "AutoAccept", "AutoComit")
        ):
            route = replace(route, blocked="client_condition")
        if settings:
            if settings.model_fields_set - (
                LOCAL_FIELDS | ({"client_steps"} if settings.refinement_prerequisite else set())
            ):
                raise ValueError(f"Only missing local conditions may be configured for mission {key}")
            if settings.refinement_prerequisite and (
                settings.model_fields_set != {"refinement_prerequisite", "client_steps"}
                or route.source != "client_steps"
                or route.blocked
                or len(route.parents) != 1
                or route.fields != {"client_steps": settings.client_steps}
                or catalog[settings.refinement_prerequisite.client_mission_id][2] != (2, 13)
            ):
                raise ValueError(f"A refinement gate requires its exact intermediate client lesson for mission {key}")
            if settings.story_entry:
                if settings.model_fields_set != {"story_entry"} or route.source != "root" or key in roots:
                    raise ValueError(f"A story entry requires an exclusive unlinked story mission {key}")
                gate = (access or {}).get(str(key))
                history = MissionAccess.parse(gate, key) if gate else None
                parents = set(history.all_of + history.any_of) if history else set()
                if key in story_rejections:
                    blocked = story_rejections[key]
                elif not story_entry_access(key, gate, configured):
                    blocked = "story_entry_access"
                else:
                    blocked = None
                    parents &= configured
                route = Route("story_entry", tuple(sorted(parents)), blocked=blocked)
            if settings.grounded_if_unspecified and (
                settings.model_fields_set != {"grounded_if_unspecified"}
                or route.source != "automatic"
                or route.blocked
                or len(route.parents) != 1
                or route.fields != {"automatic_from": [{"mission_id": route.parents[0], "column": "NextMisID0"}]}
                or catalog[key][2] != (12, 5)
            ):
                raise ValueError(f"An unspecified ground walk requires one catalog letter successor for mission {key}")
            if settings.escort:
                if settings.model_fields_set != {"escort"}:
                    raise ValueError(f"A rescue requires its full mounted route for mission {key}")
                route = Route("escort", (escorts[key][0],))
            if settings.accept_in_arrival and (
                settings.model_fields_set != {"accept_in_arrival"}
                or route.source != "direct"
                or route.blocked
                or len(route.parents) != 1
            ):
                raise ValueError(f"A manual walk requires an unconditional private predecessor for mission {key}")
            if settings.accept_at_report and (
                route.source != "direct" or route.parents != (settings.accept_at_report,) or route.blocked
            ):
                route = replace(route, blocked="report_handoff")
            if settings.move_recipient and (route.source != "direct" or route.blocked or len(route.parents) != 1):
                raise ValueError(f"Relocation requires one direct catalog predecessor for mission {key}")
            if settings.turn_in_trigger:
                if (
                    incoming[key]
                    or (settings.turn_in_trigger == 11 and key not in letters)
                    or rows[key]["AutoAccept"] != "1"
                    or rows[key]["AutoAcceptTrigerType"] != str(settings.turn_in_trigger)
                ):
                    raise ValueError(f"Local trigger conflicts with mounted route for mission {key}")
                route = Route("root")
            if parents := settings.local_parents:
                if (
                    route.source != "root"
                    or route.blocked
                    or key in roots
                    or key in parents
                    or not server.issuperset(parents)
                ):
                    raise ValueError(f"Invalid or conflicting local prerequisite for mission {key}")
                route = Route("local", tuple(parents))
            excluded = set(settings.excluded_missions or ())
            if key in excluded or excluded.intersection(route.parents) or excluded - catalog.keys() - configured:
                raise ValueError(f"Invalid exclusions for mission {key}")
            route = replace(route, fields=route.fields | settings.model_dump(exclude_defaults=True))
        if key in choice_ids:
            if key not in verified_choices or route.blocked or route.source != "direct" or route.fields:
                route = replace(route, blocked="choice_condition")
            else:
                left, right = verified_choices[key]
                route = replace(route, fields={"choose_branch": {"left_mission_id": left, "right_mission_id": right}})
        elif key in chosen_successors:
            parent = chosen_successors[key]
            if route.source != "automatic" or route.blocked or route.parents != (parent,) or settings:
                route = replace(route, blocked="choice_condition")
            else:
                route = Route("choice", (parent,), {"choice_prerequisite": parent})
        if key in dialogue_ids:
            if (
                key in dialogue_rejections
                or route.blocked
                or route.source not in ("direct", "alternatives")
                or not route.parents
                or route.fields.keys() - {"prerequisite_alternatives"}
            ):
                route = replace(route, blocked=dialogue_rejections.get(key, "dialogue_condition"))
            else:
                route = replace(route, fields=route.fields | {"event_id": key, "dialogue_event": True})
        if key in reviewed_ids:
            if key in reviewed_rejections or route.blocked or route.source != "direct" or route.fields:
                route = replace(route, blocked=reviewed_rejections.get(key, "reviewed_dialogue_dependency"))
            else:
                route = replace(route, fields={"reviewed_dialogue": True})
        if key in report_only_dialogues:
            automatic = rows[key]["AutoAccept"] == "1"
            expected = (
                {"automatic_from": [{"mission_id": route.parents[0], "column": "NextMisID0"}]}
                if automatic and len(route.parents) == 1
                else {}
            )
            if (
                route.source != ("automatic" if automatic else "direct")
                or route.blocked
                or len(route.parents) != 1
                or route.fields != expected
                or settings
                or (not automatic and not (access or {}).get(str(key), {}).get("min_level"))
            ):
                route = replace(route, blocked="report_only_dialogue_dependency")
            else:
                route = replace(route, fields=route.fields | {"report_only_dialogue": True})
        if key in personal_levels:
            if (
                route.source != "automatic"
                or route.blocked
                or len(route.parents) != 1
                or route.fields != {"automatic_from": [{"mission_id": route.parents[0], "column": "NextMisID0"}]}
                or catalog[key][2] != (2, 8)
                or settings
            ):
                route = replace(route, blocked="personal_level_dependency")
            else:
                route = replace(route, fields=route.fields | {"personal_level_report": True})
        if (
            route.source == "root"
            and key not in roots
            and key not in story_ids
            and not route.blocked
            and not (
                policy.profession_report_entries
                and not incoming[key]
                and profession_report_entry(catalog[key], rows[key], (access or {}).get(str(key)))
            )
        ):
            route = replace(route, blocked="unapproved_entry")
        if route.fields.get("turn_in_trigger") and route.fields.get("prerequisite_id"):
            auto_targets[route.fields["prerequisite_id"]].add(key)
        for edge in route.fields.get("automatic_from", ()):
            auto_targets[edge["mission_id"]].add(key)
        routes[key] = route
    for targets in auto_targets.values():
        if len(targets) > 1:
            for key in targets:
                routes[key] = replace(routes[key], blocked="competing_automatic")
    return routes


def select_chains(routes, candidates, check, *, existing=()):
    """Verify every first-admission route before publishing its descendants.

    Keep every declared alternative, but only validate a parent that can precede
    the one-time admission. Mutually independent cyclic entries cannot be checked
    in the loader's linear order and are withheld.

    Args:
        routes: Mounted and locally supplied dependency plans.
        candidates: IDs with supported actions.
        check: Validate a candidate against all active handoffs or raise ValueError.
        existing: Missions in the current world.

    Returns:
        Admitted IDs in deterministic order and the first failure for each other ID.
    """
    enabled = set(existing)
    ids = set(candidates) - enabled
    incoming, alternatives = {}, {}
    for key in sorted(ids):
        route = routes[key]
        incoming[key] = route.parents
        if route.automatic_sibling is not None:
            incoming[key] += (route.automatic_sibling,)
        if "prerequisite_alternatives" in route.fields or "prerequisite_any_of" in route.fields:
            alternatives[key] = route.parents
    remaining = dict(incoming)
    review = remaining.copy()
    admitted, held = [], {}
    blocked = {key for key in ids if routes[key].blocked}
    while remaining:
        pending = TopologicalSorter()
        for key, parents in review.items():
            pending.add(key, *sorted(remaining.keys() & set(parents)))
        try:
            pending.prepare()
        except CycleError:
            pass
        while pending.is_active():
            for key in sorted(pending.get_ready()):
                pending.done(key)
                remaining.pop(key)
                route = routes[key]
                if route.blocked:
                    held[key] = route.blocked
                    continue
                if route.automatic_sibling is not None and route.automatic_sibling not in enabled:
                    held[key] = "pending_automatic"
                    continue
                parents = tuple(parent for parent in route.parents if parent in enabled and parent in review[key])
                if (key in alternatives and not parents) or (key not in alternatives and parents != route.parents):
                    held[key] = "pending_parent"
                    continue
                try:
                    check(key, parents)
                except ValueError as error:
                    held[key] = str(error)
                    continue
                enabled.add(key)
                admitted.append(key)
        if not remaining:
            break
        stalled_review = {key: review[key] for key in remaining}
        review = linearize_prerequisites(remaining, alternatives, existing=enabled, blocked=blocked)
        if review == stalled_review:
            break
    if remaining:
        reachable = positive_closure(remaining, alternatives, existing=enabled, blocked=blocked)
        missing = {parent for parents in remaining.values() for parent in parents if parent not in remaining}
        possible = positive_closure(remaining, alternatives, existing=enabled | missing, blocked=blocked)
        for key in sorted(remaining):
            if key in reachable:
                held[key] = "nonlinear_dependency"
            elif key in possible:
                sibling = routes[key].automatic_sibling
                held[key] = "pending_automatic" if sibling is not None and sibling not in enabled else "pending_parent"
            else:
                held[key] = routes[key].blocked or "cyclic_dependency"
    return admitted, held


def forecast_dependencies(routes, reasons, existing):
    """Count pending action templates that would reach review after one blocker is resolved.

    Reuse the admission graph for alternatives and mandatory sibling branches.
    These projections never run geometry, NPC, reward or world validation.

    Args:
        routes: Candidate dependency evidence for each pending quest.
        reasons: Unassigned server quests and the first reason for each refusal.
        existing: Server missions actually enabled in this pass.

    Returns:
        Candidate IDs by blocker, a deduplicated total, and remaining dependencies.
    """
    waiting = {key for key, reason in reasons.items() if reason in ("pending_parent", "pending_automatic")}
    blockers = {
        blocker
        for key in waiting
        for blocker in (*routes[key].parents, routes[key].automatic_sibling)
        if blocker in reasons and blocker not in waiting
    }
    groups = {}
    covered = set()
    for blocker in sorted(blockers):
        admitted, _ = select_chains(routes, waiting, lambda *_: None, existing=existing | {blocker})
        if admitted:
            groups[blocker] = sorted(admitted)
            covered.update(admitted)
    return {
        "waiting": len(waiting),
        "distinct": len(covered),
        "by_blocker": dict(sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))),
        "requires_more": sorted(waiting - covered),
    }
