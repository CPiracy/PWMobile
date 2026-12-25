"""Price a complete author plan and release only explicitly reviewed NPC jobs."""

import argparse
import json
from pathlib import Path
from typing import Annotated, Literal

from compile_authored_mission_rules import compile_plan, export_toml
from draft_mission_worklist import draft_worklist
from pydantic import Field, model_validator

from pwm.config.base import Model, Name, read_json_profile, read_profile_document
from pwm.config.mission_access import MissionAccess
from pwm.config.mission_levels import raw_level
from pwm.config.mission_rules import Dependencies, FallbackReward, Rule, SourceSpawn, Spawn
from pwm.config.open_defeats import OpenDefeatType
from pwm.config.profile_fields import Count, Distance, Id, IdKey, Point
from pwm.config.quests import ChoiceBranches, ClientAccept, DistinctMissionIds, Instance, RefinementTarget, RideTarget


class Goal(Model):
    """A priced objective shared by the explicitly listed missions."""

    kind: Name
    pay: Name
    ids: Annotated[DistinctMissionIds, Field(min_length=1)]
    counts: Annotated[list[Id], Field(min_length=1, max_length=3)] | None = None
    level: Id | None = None
    stage: Count | None = None
    floor: Id | None = None
    percent: Annotated[int, Field(gt=0, le=100)] | None = None
    min_players: Id | None = None
    seconds: Id | None = None
    radius: Distance | None = None


class Offer(Dependencies):
    """Optional independent entry and expected event for a reviewed NPC job."""

    copy_scene: Instance | None = None
    choose_branch: ChoiceBranches | None = None
    refine_gear: RefinementTarget | None = None
    return_point: Literal["giver", "delivery"] | None = None
    mounted_target_scene: int | None = None
    entry_source: Literal["catalog", "scene"] = "catalog"
    client_copy: bool = False
    client_accept: ClientAccept | None = None
    move_recipient: bool = False
    report_at_area: bool = False
    turn_in_on_interaction: bool = False
    turn_in_on_move: bool = False
    turn_in_on_public_move: bool = False
    turn_in_on_defeat: bool = False
    turn_in_on_return: bool = False
    arrival_report: bool = False
    defeat_spawn: list[Spawn | SourceSpawn] | None = None
    open_defeat_type: OpenDefeatType | None = None
    open_defeat_hp: Id | None = None
    source_return: list[Point] | None = None
    target_height: int | float | None = None
    dialogue: bool = False
    mount_ride: RideTarget | None = None
    arrival_scene: Id | None = None
    event_id: Id | None = None
    script_id: Id | None = None
    time_limit_seconds: Id | None = None
    reach_point: Literal["target", "delivery", "giver"] | None = None
    correct_contact_height: Literal["giver", "delivery", "both"] | None = None

    @model_validator(mode="after")
    def complete_open_defeat(self):
        """Require the type, health and authored spawn group together.

        Returns:
            The validated offer.

        Raises:
            ValueError: An open defeat is incompletely configured.
        """
        if (self.open_defeat_type is None) != (self.open_defeat_hp is None) or (
            self.open_defeat_type is not None and not self.defeat_spawn
        ):
            raise ValueError("An open defeat requires its exact type, health and checked spawns")
        sources = [spawn for spawn in self.defeat_spawn or () if isinstance(spawn, SourceSpawn)]
        if sources:
            if self.open_defeat_type is None or len(sources) != len(self.defeat_spawn) or self.source_return is None:
                raise ValueError("Source defeat placements require a complete open defeat route")
        elif self.source_return is not None:
            raise ValueError("A source return path requires source defeat placements")
        return self


class Completion(Model):
    """Document the required server evidence and validate the shape of one kind of goal."""

    proof: Name
    required: list[Name] = Field(default_factory=list)
    optional: list[Name] = Field(default_factory=list)

    def verify(self, goal):
        """Check author parameters without enabling gameplay or generating a reward.

        Args:
            goal: One priced group, including those held in reserve.

        Raises:
            ValueError: A proof is blank or the declared parameters do not match the group.
        """
        identity = {"kind", "pay", "ids"}
        present = goal.model_fields_set - identity
        allowed = set(self.required + self.optional)
        if (
            not self.proof.strip()
            or len(allowed) != len(self.required) + len(self.optional)
            or not allowed <= Goal.model_fields.keys() - identity
            or not set(self.required) <= present <= allowed
            or any(getattr(goal, name) is None for name in present)
        ):
            raise ValueError(f"Invalid completion rule for {goal.kind} at mission {goal.ids[0]}")


class BalancePlan(Model):
    """Keep author decisions separate from the subset ready for execution."""

    completion: dict[Name, Completion] | None = None
    payouts: dict[Name, FallbackReward]
    cultivation_fallback: dict[IdKey, Id] = Field(default_factory=dict)
    access: dict[IdKey, dict[str, int | list[int]]] = Field(default_factory=dict)
    goals: list[Goal]
    offers: Annotated[dict[IdKey, Offer], Field(min_length=1)]


def offer_action(goal, offer=None):
    """Convert reviewed objectives without dropping requirements.

    Args:
        goal: Authored goal selected for publication.
        offer: Optional route-specific settings for the selected goal.

    Returns:
        An action accepted by the ordinary mission compiler.

    Raises:
        ValueError: The goal requires any other completion signal.
    """
    parameters = goal.model_fields_set - {"kind", "pay", "ids"}
    if offer and offer.personal_level_report:
        if (
            goal.kind != "reach_level"
            or parameters != {"stage", "level"}
            or offer.model_dump(exclude_defaults=True).keys() - {"personal_level_report", "automatic_from"}
        ):
            raise ValueError("A personal level report requires one exact level objective")
        return {"reach_level": raw_level(goal.stage, goal.level)}
    if offer and offer.escort:
        if (
            goal.kind != "reach"
            or parameters != {"radius"}
            or not goal.radius
            or offer.model_fields_set != {"escort", "script_id", "event_id"}
            or not offer.script_id
            or not offer.event_id
        ):
            raise ValueError("A rescue requires one checked endpoint and a scripted public exit")
        return {"reach": {"point": "target", "radius": goal.radius, "requires_interaction": False}}
    if goal.kind == "read_message" or (offer and offer.turn_in_trigger == 11):
        if (
            goal.kind != "read_message"
            or not offer
            or offer.turn_in_trigger != 11
            or parameters
            or offer.model_fields_set - {"turn_in_trigger", "prerequisite_id", "automatic_from"}
        ):
            raise ValueError("A letter requires one verified trigger and a reading objective")
        return {"read_message": True}
    if offer and (offer.portal_entry or offer.area_action):
        if (
            not offer.portal_entry
            or goal.kind != "change_scene"
            or parameters
            or not offer.arrival_scene
            or len(offer.client_steps or ()) != int(offer.area_action)
            or offer.model_fields_set - {"portal_entry", "arrival_scene", "area_action", "client_steps"}
        ):
            raise ValueError("A portal requires an arrival and at most one checked area step")
        return {"arrival_scene": offer.arrival_scene}
    if offer and offer.accept_in_arrival:
        if (
            goal.kind != "reach"
            or parameters != {"radius"}
            or not goal.radius
            or not offer.turn_in_on_move
            or offer.reach_point != "target"
            or bool(offer.script_id) != bool(offer.event_id)
            or (offer.event_id and offer.event_id not in goal.ids)
            or offer.model_fields_set - {"accept_in_arrival", "turn_in_on_move", "reach_point", "script_id", "event_id"}
        ):
            raise ValueError("A manual private walk requires one mounted destination")
        return {"reach": {"point": "target", "radius": goal.radius, "requires_interaction": False}}
    if offer and offer.choose_branch:
        if (
            goal.kind != "choose_branch"
            or parameters
            or offer.model_fields_set - {"choose_branch", "correct_contact_height"}
        ):
            raise ValueError("A branch choice requires exactly two explicit successors")
        return {"choose_branch": offer.choose_branch.model_dump(exclude_defaults=True)}
    if offer and offer.refine_gear:
        if (
            goal.kind != "refine_gear"
            or parameters - {"level"}
            or offer.refine_gear.level != (goal.level or 1)
            or len(offer.client_steps or ()) > 1
            or bool(offer.client_steps) != bool(offer.script_id)
            or bool(offer.client_steps) != bool(offer.event_id)
            or offer.model_fields_set
            - {"refine_gear", "client_steps", "script_id", "event_id", "correct_contact_height"}
        ):
            raise ValueError("A workshop requires a single supported rank and contact")
        return {"refine_gear": offer.refine_gear.model_dump(exclude_defaults=True)}
    if offer and offer.turn_in_on_interaction:
        if (
            goal.kind != "reach"
            or parameters != {"radius"}
            or offer.reach_point != "delivery"
            or offer.model_fields_set
            - {"turn_in_on_interaction", "reach_point", "correct_contact_height", "excluded_missions"}
        ):
            raise ValueError("An area interaction requires one manual destination")
        return {"reach": {"point": "delivery", "radius": goal.radius, "requires_interaction": True}}
    if offer and offer.turn_in_on_public_move:
        if (
            goal.kind != "reach"
            or parameters != {"radius"}
            or offer.reach_point != "target"
            or offer.model_fields_set
            - {
                "turn_in_on_public_move",
                "reach_point",
                "correct_contact_height",
                "excluded_missions",
                "prerequisite_alternatives",
                "prerequisite_id",
                "prerequisite_any_of",
            }
        ):
            raise ValueError("A public movement objective requires one local area")
        return {"reach": {"point": "target", "radius": goal.radius, "requires_interaction": False}}
    if offer and offer.copy_scene:
        if goal.kind == "combat_encounter" or goal.kind == "speak" and offer.client_steps:
            trial = offer.copy_scene
            required = {"entry_source", "return_point", "copy_scene", "correct_contact_height"}
            if goal.kind == "speak":
                required.update(("client_steps", "battle_admission"))
            elif offer.turn_in_on_return:
                required.update(("turn_in_on_return", "event_id"))
            if (
                parameters
                or offer.model_dump(exclude_defaults=True).keys() != required
                or goal.kind == "speak"
                and len(offer.client_steps) != 1
                or (offer.turn_in_on_return and offer.event_id not in goal.ids)
                or offer.return_point != "giver"
                or offer.correct_contact_height != "both"
                or trial.model_dump(exclude_none=True).keys()
                != {"scene_class", "min_level", "professions", "excluded_missions", "defeat_targets"}
                or len(trial.defeat_targets) != 1
            ):
                raise ValueError("A private encounter requires one opponent and a checked public return")
            return {"copy_scene": trial.model_dump(exclude_none=True)}
        training = (
            goal.kind == "training_defeat"
            and offer.script_id
            and offer.branch
            and offer.client_steps
            and offer.copy_scene.defeat_targets
        )
        if (
            (goal.kind != "clear_instance" and not training)
            or parameters
            or offer.dialogue
            or offer.reach_point
            or offer.arrival_scene
            or offer.mount_ride
            or offer.defeat_spawn
            or offer.time_limit_seconds
            or offer.target_height is not None
            or not (offer.copy_scene.defeat_targets or offer.copy_scene.events)
        ):
            raise ValueError("A copy requires its own clear-instance objective and verified events or targets")
        return {"copy_scene": offer.copy_scene.model_dump(exclude_none=True)}
    if offer and offer.open_defeat_type is not None:
        spawns = offer.defeat_spawn
        collect = goal.kind == "collect_defeat_drops"
        pair = offer.open_defeat_type
        valid_event = (
            offer.event_id in goal.ids
            if pair == [2, 6]
            else offer.event_id is None or pair == [2, 2] and offer.event_id in goal.ids
        )
        if (
            goal.kind not in ("defeat", "collect_defeat_drops")
            or pair[1] != (6 if collect else 2)
            or parameters != {"counts"}
            or goal.counts != [len(spawns)]
            or offer.turn_in_on_defeat
            or offer.automatic_from
            or offer.open_at_npc
            or offer.open_at_delivery
            or offer.script_id
            or not valid_event
            or offer.copy_scene
            or offer.branch
        ):
            raise ValueError("An open defeat requires one exact manual defeat objective")
        loot = {
            "count": len(spawns),
            "per_defeat": 1,
            "spawn": [spawn.model_dump() for spawn in spawns],
            "open_defeat_type": offer.open_defeat_type,
            "open_defeat_hp": offer.open_defeat_hp,
        }
        if offer.source_return is not None:
            loot["source_return"] = offer.source_return
        return {"loot": loot}
    if offer and (offer.turn_in_on_defeat or offer.defeat_spawn is not None):
        spawns = offer.defeat_spawn
        if (
            offer.turn_in_on_defeat
            and spawns
            and goal.kind == "defeat"
            and parameters == {"counts"}
            and goal.counts == [len(spawns)]
            and len({spawn.server_id for spawn in spawns}) == len(spawns)
            and len({tuple(spawn.offset) for spawn in spawns}) == len(spawns)
            and offer.automatic_from
            and offer.script_id
            and not offer.model_fields_set
            - {"turn_in_on_defeat", "defeat_spawn", "automatic_from", "script_id", "event_id"}
        ):
            return {"loot": {"count": len(spawns), "per_defeat": 1, "spawn": [spawn.model_dump() for spawn in spawns]}}
        raise ValueError(f"Unsupported private defeat: {goal.kind}")
    if offer and offer.arrival_report:
        if not (
            goal.kind == "reach"
            and parameters == {"radius"}
            and goal.radius
            and offer.reach_point == "delivery"
            and offer.automatic_from
            and offer.script_id
            and not offer.model_fields_set
            - {"arrival_report", "automatic_from", "reach_point", "script_id", "correct_contact_height"}
        ):
            raise ValueError("Unsupported private arrival report")
    if offer and offer.turn_in_on_move and goal.kind == "survey":
        if (
            parameters != {"radius"}
            or not goal.radius
            or offer.reach_point != "target"
            or len(offer.automatic_from or ()) != 1
            or offer.automatic_from[0].column != "NextMisID0"
            or offer.model_fields_set - {"turn_in_on_move", "automatic_from", "reach_point"}
        ):
            raise ValueError("An automatic private survey requires one mounted target")
        return {"reach": {"point": "target", "radius": goal.radius, "requires_interaction": False}}
    if offer and (offer.target_height is not None or offer.turn_in_on_move):
        if not (
            offer.turn_in_on_move
            and offer.automatic_from
            and offer.reach_point in ("delivery", "target")
            and goal.kind == "reach"
            and offer.script_id
        ):
            raise ValueError(f"Unsupported private walk: {goal.kind}")
    if offer and offer.mount_ride:
        if (
            goal.kind == "ride_mount"
            and not parameters
            and offer.script_id
            and offer.automatic_from
            and not (
                offer.arrival_scene
                or offer.dialogue
                or offer.open_at_delivery
                or offer.reach_point
                or offer.time_limit_seconds
                or offer.open_at_npc
            )
        ):
            return {"mount_ride": offer.mount_ride.model_dump()}
        raise ValueError(f"Unsupported riding objective: {goal.kind}")
    if offer and offer.arrival_scene:
        if (
            goal.kind == "survey"
            and parameters == {"radius"}
            and goal.radius
            and offer.pickup_counts
            and len(offer.client_steps or ()) == 1
            and (not offer.event_id or offer.event_id in goal.ids)
            and not offer.model_fields_set
            - {"arrival_scene", "client_steps", "pickup_counts", "pickup_action", "event_id"}
        ):
            return {"arrival_scene": offer.arrival_scene, "departure_radius": goal.radius}
        if (
            goal.kind == "change_scene"
            and not parameters
            and offer.script_id
            and not (offer.dialogue or offer.open_at_delivery or offer.reach_point or offer.time_limit_seconds)
        ):
            return {"arrival_scene": offer.arrival_scene}
        raise ValueError(f"Unsupported transfer objective: {goal.kind}")
    if offer and (offer.open_at_delivery or offer.dialogue):
        inspection = goal.kind == "inspect" and offer.automatic_from and offer.dialogue and not offer.client_steps
        if (
            (goal.kind == "speak" or inspection)
            and not parameters
            and not offer.reach_point
            and not offer.time_limit_seconds
        ):
            return {"speak": True}
        raise ValueError(f"Unsupported dialogue objective: {goal.kind}")
    if offer and offer.time_limit_seconds:
        if (
            goal.kind == "fish"
            and parameters == {"radius"}
            and goal.radius
            and offer.script_id
            and not offer.reach_point
        ):
            return {"submerged_radius": goal.radius, "time_limit_seconds": offer.time_limit_seconds}
        raise ValueError(f"Unsupported timed objective: {goal.kind}")
    if offer and offer.reach_point:
        if offer.reach_point == "giver":
            if (
                goal.kind == "departure_talk"
                and parameters == {"radius"}
                and goal.radius
                and offer.client_steps
                and offer.event_id
            ):
                return {"reach": {"point": "giver", "radius": goal.radius, "requires_interaction": True}}
            raise ValueError("Unsupported departure objective")
        if goal.kind in {"reach", "survey"} and parameters == {"radius"} and goal.radius:
            action = {"point": offer.reach_point, "radius": goal.radius, "requires_interaction": False}
            if offer.target_height is not None:
                action["target_height"] = offer.target_height
            return {"reach": action}
        raise ValueError(f"Unsupported waypoint objective: {goal.kind}")
    if goal.kind == "reach_level" and parameters == {"stage", "level"} and goal.stage == 0 and goal.level:
        return {"reach_level": goal.level}
    if goal.kind == "pay_silver" and parameters == {"counts"} and goal.counts and len(goal.counts) == 1:
        return {"pay_silver": goal.counts[0]}
    if goal.kind == "wait" and parameters == {"seconds"} and goal.seconds:
        return {"countdown_seconds": goal.seconds}
    if goal.kind in {"speak", "deliver", "inspect"} and not parameters:
        return {"complete_on_accept": True}
    raise ValueError(f"Unsupported NPC objective: {goal.kind} with {sorted(parameters)}")


def compile_balance(report, document):
    """Verify all priced goals before compiling the explicit runtime subset.

    Args:
        report: Full numeric-reference report from the base world.
        document: Decoded balance plan including reviewed NPC offers.

    Returns:
        Ordinary compiled draft for validation on the selected world.

    Raises:
        ValueError: Coverage, reward references, or released rules are inconsistent.
    """
    plan = BalancePlan.model_validate(document)
    if plan.completion is not None:
        if drift := plan.completion.keys() ^ {goal.kind for goal in plan.goals}:
            raise ValueError(f"Inconsistent completion coverage: {sorted(drift)}")
        for goal in plan.goals:
            plan.completion[goal.kind].verify(goal)
    rows = draft_worklist(report)["entries"]
    by_id = {}
    for goal in plan.goals:
        if goal.pay not in plan.payouts:
            raise ValueError(f"Unknown payout {goal.pay}")
        milestone = goal.kind in {"reach_level", "cultivation_rank", "progress_threshold", "next_daily_reset"}
        if goal.kind == "reach_level" and (goal.level is None) != (goal.stage is None):
            raise ValueError(f"Unsupported partial level fallback for mission {goal.ids[0]}")
        if milestone and plan.payouts[goal.pay].experience:
            raise ValueError(f"{goal.kind} cannot issue experience toward the next level")
        if goal.kind == "pay_silver":
            if plan.payouts[goal.pay].silver:
                raise ValueError("A silver payment cannot refund its own fee")
            if not goal.counts or len(goal.counts) != 1:
                raise ValueError("Unsupported payment without one exact silver cost")
        if goal.kind == "defeat_all_groups" and len(goal.counts or []) < 2:
            raise ValueError("Distinct enemy groups require separate counters")
        if goal.min_players is not None and goal.min_players < 2:
            raise ValueError("Group goals require at least two players")
        for key in goal.ids:
            if key in by_id:
                raise ValueError(f"Duplicate objective for mission {key}")
            by_id[key] = goal
    if missing := by_id.keys() ^ {row["mission_id"] for row in rows}:
        raise ValueError(f"Balance coverage mismatch: {sorted(missing)}")
    for selector, values in plan.access.items():
        key = int(selector)
        if key not in by_id or not MissionAccess.parse(values, key):
            raise ValueError(f"Invalid admission for mission {key}")
    for key in plan.cultivation_fallback:
        if int(key) not in by_id or by_id[int(key)].kind != "cultivation_rank":
            raise ValueError(f"Rank assignment requires a cultivation goal for mission {key}")
    rewards, fallbacks = {}, {}
    for row in rows:
        key, bonus = row["mission_id"], row["bonus_id"]
        if not row["limit_id"] or not row["logic_id"] or row["reference_state"] == "invalid":
            raise ValueError(f"Invalid numeric references for mission {key}")
        price = plan.payouts[by_id[key].pay]
        if not bonus:
            fallbacks[str(key)] = price
        elif rewards.setdefault(bonus, price) != price:
            raise ValueError(f"Conflicting payout for shared bonus {bonus}")

    templates, assignments = {}, []
    for identifier, offer in plan.offers.items():
        key = int(identifier)
        if key not in by_id:
            raise ValueError(f"Unknown NPC offer {key}")
        goal = by_id[key]
        templates[identifier] = {
            "rule": {
                "action": offer_action(goal, offer),
                **offer.model_dump(
                    exclude_defaults=True,
                    exclude={
                        "copy_scene",
                        "choose_branch",
                        "refine_gear",
                        "time_limit_seconds",
                        "reach_point",
                        "dialogue",
                        "arrival_scene",
                        "mount_ride",
                        "target_height",
                        "defeat_spawn",
                        "open_defeat_type",
                        "open_defeat_hp",
                        "source_return",
                    },
                ),
            },
            "reward": plan.payouts[goal.pay].model_dump(exclude_none=True),
        }
        assignments.append({"template": identifier, "mission_ids": [key]})
    draft = compile_plan(report, {"templates": templates, "assignments": assignments})
    for rule in draft["rules"]:
        if gate := plan.access.get(str(rule["mission_id"])):
            rule["access"] = gate
            Rule.model_validate(rule)
    draft["reserved_rewards"] = {
        str(key): price.model_dump(exclude_none=True)
        for key, price in rewards.items()
        if str(key) not in draft["fixed_rewards"]
    }
    draft["reserved_fallbacks"] = {
        key: price.model_dump(exclude_none=True) for key, price in fallbacks.items() if key not in plan.offers
    }
    return draft


def main():
    """Export reviewed NPC jobs and separate prospective prices without changing a running profile."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True, help="Base world report with references")
    parser.add_argument("--balance", type=Path, required=True, help="Commented objective and payout TOML")
    parser.add_argument("--output-dir", type=Path, required=True, help="New directory for reviewed NPC rules")
    args = parser.parse_args()
    try:
        report = read_json_profile(args.report)
        draft = compile_balance(report, read_profile_document(args.balance))
        export_toml(args.output_dir, draft)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(
        json.dumps(
            {"priced": report["selected"], "exported": len(draft["rules"]), "pending": draft["unassigned_count"]}
        )
    )


if __name__ == "__main__":
    main()
