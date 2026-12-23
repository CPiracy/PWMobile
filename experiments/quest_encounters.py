"""Build personal, single-opponent encounters from checked local author decisions."""

from dataclasses import replace
from typing import Annotated

from pydantic import Field, model_validator
from quest_copy_routes import checked_trip

from pwm.config.base import Model
from pwm.config.mission_catalog import localized_rows
from pwm.config.mission_destinations import mounted_ground
from pwm.config.mission_encounters import BattleAdmission, battle_admission, report_battle_contact
from pwm.config.profile_fields import Distance, Id, IdKey
from pwm.config.starter_missions import grounded_objective


class EncounterPlan(Model):
    """Select private battles and local actor IDs without copying mounted coordinates."""

    hp: Id
    move_speed: Distance
    actors: Annotated[dict[IdKey, Id], Field(min_length=1)]
    inherited_client_limits: list[BattleAdmission] = Field(default_factory=list)

    @model_validator(mode="after")
    def distinct_client_limits(self):
        """Require at most one explicit inherited admission per configured battle."""
        steps = [str(binding.client_mission_id) for binding in self.inherited_client_limits]
        if len(steps) != len(set(steps)) or not set(steps) <= self.actors.keys():
            raise ValueError("An inherited encounter admission requires one configured battle")
        return self

    def layout(self, root, key, row):
        """Derive a grounded, two-way private route starting at the public contact.

        Args:
            root: Mounted resource root used by the world builder.
            key: Mission that supplies the target and the local actor assignment.
            row: Verified contact fields for this mission.

        Returns:
            A private layout for the ordinary scene builder.

        Raises:
            ValueError: The destination is unrelated or a walk cannot be verified.
        """
        city, scene = int(row["AceptNpcSceneID"]), int(row["TarNpcSceneID0"])
        source = localized_rows(root, "SceneClass", {scene}, ("Type", "SourceSceneClass", "ScenePolesInfo"))[scene]
        if city <= 0 or scene == city or int(source["Type"]) != 2 or int(source["SourceSceneClass"]) != city:
            raise ValueError(f"Unverified encounter destination for mission {key}")
        _, ground = mounted_ground(root, source, scene)
        origin = tuple(float(row[f"AceptPos{axis}"]) for axis in "XYZ")
        target = tuple(float(row[f"TarPos{axis}0"]) for axis in "XYZ")
        entry = grounded_objective(key, scene, origin, ground)
        status = checked_trip(key, scene, entry, target, ground)["status"]
        if status != "round_trip":
            raise ValueError(f"Unreachable encounter for mission {key}: {status}")
        return dict(
            class_id=scene,
            source_scene=city,
            move_speed=self.move_speed,
            story_entry=list(entry),
            actors=[dict(server_id=self.actors[str(key)], target_mission_id=key)],
        )


def report_encounter(key, actor, catalog, rows, route, access, *, inherited_client_limits=()):
    """Replace a verified client-only battle and report with one payable assignment.

    Args:
        key: Payable server report.
        actor: Local ID allocated to the intervening battle.
        catalog: Current mission links.
        rows: Contacts and actions for both steps and the predecessor.
        route: Candidate linear route from the shared dependency resolver.
        access: Reviewed access rules by server mission ID.
        inherited_client_limits: Explicit local approvals when limit references differ.

    Returns:
        A manual battle at the previous contact with the parent's class gate.

    Raises:
        ValueError: Another condition would be lost or admission is unverified.
    """
    steps = route.fields.get("client_steps", ())
    if (
        route.source != "client_steps"
        or route.blocked != "client_condition"
        or len(steps) != 1
        or len(route.parents) != 1
    ):
        raise ValueError(f"Ambiguous encounter predecessor for mission {key}")
    step, parent = steps[0], route.parents[0]
    gate = access.get(str(parent))
    if (
        not gate
        or not gate.get("professions")
        or not gate.get("min_level")
        or route.fields != {"client_steps": [step], "automatic_from": [{"mission_id": parent, "column": "NextMisID0"}]}
    ):
        raise ValueError(f"Missing encounter admission for mission {key}")
    binding, _ = battle_admission(parent, step, rows, gate)
    if binding.limit_id != binding.parent_limit_id and binding not in inherited_client_limits:
        raise ValueError(f"Unverified encounter admission for mission {step}: different client limit")
    battle = report_battle_contact(catalog, parent, step, key, rows[parent], rows[step], rows[key])
    fields = battle_fields(actor, battle, gate)
    return replace(
        route, fields=fields | {"client_steps": [step], "battle_admission": binding.model_dump()}, blocked=None
    )


def encounter_fields(key, actor, pair, row, route, gate):
    """Bind one personal target to the exact career and predecessor contract.

    Args:
        key: Mission selected in the encounter plan.
        actor: Local actor ID used by the checked private layout.
        pair: Mounted objective type and logic family.
        row: Mounted triggers, actions and contacts.
        route: Resolved prerequisite from the mission graph.
        gate: Independently reviewed player access requirements.

    Returns:
        The ordinary copy action and its explicit return policy.

    Raises:
        ValueError: The goal has extra requirements or lacks a complete admission rule.
    """
    automatic = row["AutoComit"] == "1"
    event = int(row["EventTriggerID"])
    if (
        pair != (2, 7)
        or route.source != "direct"
        or route.fields
        or route.blocked
        or len(route.parents) != 1
        or not gate
        or set(gate) != {"min_level", "professions", "any_of"}
        or gate["any_of"] != list(route.parents)
        or row["AutoAccept"] != "0"
        or row["AutoAcceptTrigerType"] not in ("0", "1")
        or row["AutoComit"] not in ("0", "1")
        or (not automatic and event > 0)
        or (
            automatic
            and (
                event != key
                or row["AceptNpcDataID"] != row["ComitNpcDataID"]
                or any(float(row["AceptPos" + axis]) != float(row["ComitPos" + axis]) for axis in "XYZ")
            )
        )
        or any(int(row[f]) > 0 for f in ("LogicID1", "LogicID2", "ScriptID"))
        or any(row[f] != "0" for f in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"))
        or any(
            int(row[f]) <= 0
            for f in ("AceptNpcSceneID", "AceptNpcDataID", "ComitNpcDataID", "TarNpcSceneID0", "TarNpcDataID0")
        )
        or row["AceptNpcSceneID"] != row["ComitNpcSceneID"]
        or row["TarNpcSceneID0"] == row["AceptNpcSceneID"]
    ):
        raise ValueError(f"Unverified encounter for mission {key}")
    fields = battle_fields(actor, row, gate)
    if automatic:
        fields.update(turn_in_on_return=True, event_id=key)
    return fields


def battle_fields(actor, row, gate):
    """Build the shared private fight and checked return to the original giver.

    Args:
        actor: Authored opponent assignment.
        row: Validated source contacts.
        gate: Required level and career list.

    Returns:
        Standard copy fields for a single battle with a public return.
    """
    return dict(
        copy_scene=dict(
            scene_class=int(row["TarNpcSceneID0"]),
            excluded_missions=[],
            min_level=gate["min_level"],
            professions=gate["professions"],
            defeat_targets=[actor],
        ),
        entry_source="scene",
        return_point="giver",
        correct_contact_height="both",
    )
