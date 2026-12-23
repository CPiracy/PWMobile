"""Compile reusable numeric client interaction plans without configuring quests.

Each planned operation needs a server-verified target, movement and interaction
in an authored profile. A future admission adapter must validate the exact graph
edge and the independently established client condition, then require durable
role-scoped receipts for every operation and any additional requirements before
satisfying that condition. Source completeness alone supplies no receipt.
"""

import argparse
import hashlib
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field
from quest_actions import review_actions

from pwm.config.base import Model, read_json_profile
from pwm.config.mission_catalog import predecessor_links, read_mission_links

Id = Annotated[int, Field(gt=0)]


class ActionEdge(Model):
    """One exact mounted branch and its endpoint ownership."""

    mission_id: Id
    branch: str
    client: bool | None


class ActionTarget(Model):
    """Position and ownership of a localized interaction objective."""

    scene_class: Id
    scene_kind: Literal["public", "private", "special"] | None
    npc_id: Id | None
    position: Annotated[list[float], Field(min_length=3, max_length=3)]
    flight: Literal[0, 1]
    npc_type: int | None
    npc_script: int | None
    npc_combat: int | None
    npc_dialog_radius: float | None


class ActionDefinition(Model):
    """Referenced numeric interaction behavior, including unimplemented effects."""

    target_index: int
    item_id: int
    item_count: int
    delete_on_abandon: int
    player_animation: int
    npc_animation: int
    player_effect: int
    npc_effect: int
    effect: int
    effect_y_offset: float
    sound: int
    sound_index: int
    camera: int
    world_dark: int
    command: int
    player_balloon: bool
    npc_balloon: bool
    npc_balloon_seconds: int


class ActionOperation(Model):
    """A complete numeric binding for one client action slot."""

    slot: Annotated[int, Field(ge=0, le=2)]
    logic_id: Id
    target: ActionTarget
    radius: Annotated[float, Field(gt=0)]
    seconds: Annotated[float, Field(ge=0, lt=2**31)]
    count: Id | None
    action: ActionDefinition
    requirements: list[str]


class ActionContact(Model):
    """Mounted giver or report hint, independently of target execution."""

    scene_class: Id | None
    npc: Id | None
    position: Annotated[list[float], Field(min_length=3, max_length=3)] | None
    flight: int


class DictionaryConditions(Model):
    """Additional dictionary flags that can constrain the operation sequence."""

    UsableItemID: int
    UnhideNpcDataID: int
    IsAutoSearch: int
    AutoBattleAfterSearch: int
    IsAutoPickUp: int
    PrepareAutoPickupTime: int
    SkipAcceptUI: int
    SkipComitUI: int
    InUnAceptList: int
    SearchMove: int
    ShowPermanentEffect: int


class ClientActionPlan(Model):
    """An interaction plan and its separate source requirements."""

    client_mission_id: Id
    mission_type: int
    limit_id: Id | None
    bonus_id: Id | None
    script_id: Id | None
    event_id: Id | None
    auto_accept: int
    accept_trigger: int
    auto_commit: int
    can_abandon: int
    giver: ActionContact | None
    report: ActionContact | None
    dictionary: DictionaryConditions
    incoming: list[ActionEdge]
    outgoing: list[ActionEdge]
    operations: Annotated[list[ActionOperation], Field(min_length=1, max_length=3)]
    requirements: list[str]
    source_complete: bool

    def receipt_definition(self):
        """Return a stable fingerprint of all requirements for future receipts."""
        return hashlib.sha256(("client-action-v1:" + self.model_dump_json()).encode()).hexdigest()


class RejectedActionPlan(Model):
    """An explicit source refusal with no generated operations."""

    client_mission_id: Id
    reasons: list[str]


class ActionPlanArtifact(Model):
    """Versioned review artifact, independent of the runtime profile schema."""

    version: Literal[1] = 1
    scope: Literal["all", "selection"]
    selected_ids: list[Id]
    plans: list[ClientActionPlan]
    rejected: list[RejectedActionPlan]


def _operation(slot, counts):
    """Normalize a confirmed source slot into a typed operation."""
    target, action = slot["target"], slot["action"]
    attrs = slot["npc_attributes"] or {}
    index = slot["index"]
    return ActionOperation(
        slot=index,
        logic_id=slot["logic_id"],
        target=ActionTarget(
            scene_class=target["scene_class"],
            scene_kind=slot["scene_kind"],
            npc_id=target["npc"],
            position=target["position"],
            flight=target["flight"],
            npc_type=attrs.get("NpcType"),
            npc_script=attrs.get("ScriptID"),
            npc_combat=attrs.get("CombatNPC"),
            npc_dialog_radius=attrs.get("DialogRadius"),
        ),
        radius=slot["radius"],
        seconds=slot["seconds"],
        count=counts[index] if counts and index < len(counts) else None,
        action=ActionDefinition(
            target_index=action["TarIndex"],
            item_id=action["ItemDataID"],
            item_count=action["ItemCount"],
            delete_on_abandon=action["IsDelAbandon"],
            player_animation=action["ActionIdPlayer"],
            npc_animation=action["ActionIdNpc"],
            player_effect=action["EffectIdPlayer"],
            npc_effect=action["EffectIdNpc"],
            effect=action["EffectId"],
            effect_y_offset=action["EffectYPos"],
            sound=action["SoundId"],
            sound_index=action["SoundIndex"],
            camera=action["CameraRockId"],
            world_dark=action["WorldDarkId"],
            command=action["ActionId"],
            player_balloon=action["PaoPlayer"],
            npc_balloon=action["PaoNpc"],
            npc_balloon_seconds=action["PaoNpcLastTime"],
        ),
        requirements=slot["reasons"],
    )


def _plan(key, record, catalog, incoming):
    """Build a complete operation sequence and retain every additional requirement."""
    edges_in = [
        ActionEdge(mission_id=parent, branch=branch, client=catalog[parent][0])
        for parent, branches in sorted(incoming[key].items())
        for branch in sorted(branches)
    ]
    edges_out = [
        ActionEdge(mission_id=child, branch=branch, client=catalog[child][0] if child in catalog else None)
        for branch, child in sorted(catalog[key][1].items())
    ]
    return ClientActionPlan(
        client_mission_id=key,
        mission_type=record["type"][0],
        limit_id=record["limit_id"],
        bonus_id=record["bonus_id"],
        script_id=record["script_id"],
        event_id=record["event_id"],
        auto_accept=record["auto_accept"],
        accept_trigger=record["accept_trigger"],
        auto_commit=record["auto_commit"],
        can_abandon=record["can_abandon"],
        giver=record["giver"],
        report=record["report"],
        dictionary=record["dictionary_flags"],
        incoming=edges_in,
        outgoing=edges_out,
        operations=[_operation(slot, record["counts"]) for slot in record["slots"]],
        requirements=record["reasons"],
        source_complete=not record["reasons"],
    )


def compile_client_action_plans(root, ids=None):
    """Compile exact source bindings for client-only type-14 missions.

    Args:
        root: Mounted numeric resource tree.
        ids: Optional selected mission IDs; otherwise all client action missions.

    Returns:
        Versioned preparation artifact with a typed plan or refusal for every
        selected ID. Plans with additional requirements remain incomplete.
    """
    catalog = read_mission_links(root)
    ids = list(ids) if ids is not None else None
    if ids is not None and any(type(key) is not int or key <= 0 for key in ids):
        raise ValueError("Client action plan IDs must be positive integers")
    selected = sorted(
        set(ids) if ids is not None else (key for key, row in catalog.items() if row[0] and row[2][1] == 14)
    )
    records = review_actions(root, selected, catalog=catalog)
    incoming = predecessor_links(catalog, set(selected))
    plans, rejected = [], []
    for key in selected:
        record = records[key]
        if key not in catalog or not catalog[key][0] or catalog[key][2][1] != 14:
            rejected.append(RejectedActionPlan(client_mission_id=key, reasons=["not_client_action"]))
        elif record["status"] != "confirmed":
            rejected.append(RejectedActionPlan(client_mission_id=key, reasons=record["reasons"]))
        else:
            plans.append(_plan(key, record, catalog, incoming))
    return ActionPlanArtifact(
        scope="all" if ids is None else "selection", selected_ids=selected, plans=plans, rejected=rejected
    )


def load_client_action_plans(root, path, *, expected_ids=None):
    """Reload an artifact only if every typed operation agrees with the current source.

    Args:
        root: Mounted numeric resource tree.
        path: Previously exported JSON preparation artifact.
        expected_ids: Optional required selection, enforced before source review.

    Returns:
        Independently regenerated preparation artifact.

    Raises:
        ValueError: Invalid schema, unexpected selection or stale numeric evidence.
    """
    artifact = ActionPlanArtifact.model_validate(read_json_profile(Path(path)))
    if expected_ids is not None and set(expected_ids) != set(artifact.selected_ids):
        raise ValueError("Unexpected action plan selection")
    current = compile_client_action_plans(root, None if artifact.scope == "all" else set(artifact.selected_ids))
    if current != artifact:
        raise ValueError("Action plan does not match the mounted numeric source")
    return current


def main():
    """Export or independently validate a preparation artifact."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Mounted CDN resource root")
    parser.add_argument(
        "--mission", type=int, action="append", help="Select action mission IDs; default all client actions"
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path, help="Write the typed preparation artifact")
    mode.add_argument("--verify", type=Path, help="Reload and compare an existing artifact with the current source")
    args = parser.parse_args()
    if args.output:
        artifact = compile_client_action_plans(args.root, set(args.mission) if args.mission else None)
        args.output.write_text(artifact.model_dump_json(indent=2) + "\n", encoding="utf-8")
    else:
        artifact = load_client_action_plans(args.root, args.verify, expected_ids=args.mission)
    print(
        f"plans={len(artifact.plans)} source_complete={sum(p.source_complete for p in artifact.plans)} "
        f"rejected={len(artifact.rejected)}"
    )


if __name__ == "__main__":
    main()
