"""Compile a personal barrier, a rating lesson and their existing chapter contacts."""

import argparse
import json
from contextlib import ExitStack
from pathlib import Path
from typing import Annotated, Self

import tomlkit
from acceptance_navigation import cache_route_searches
from attach_guild_commissions import check_approach, dictionary_point
from attach_quest_anniversary import festival_rewards
from attach_quest_attuned import contact
from attach_quest_defeats import append_scene_actors, staged_toml
from attach_quest_dialogues import load_profile
from attach_quest_progression_levels import grounded_position, publish_profiles
from attach_quest_route_cases import stage_companions
from audit_mission_limits import load_tables
from compile_quest_balance import BalancePlan
from prepare_quest_level_nine import order_quests
from prepare_quest_world import relocate_document
from pydantic import Field, FiniteFloat, model_validator

from pwm.config.base import Model, read_profile_document
from pwm.config.mission_catalog import (
    cache_catalog_reads,
    localized_rows,
    progress_counts,
    read_mission_contacts,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.profile_fields import Id, Point
from pwm.game.global_artifacts import ArtifactPack
from pwm.game.global_game import SceneNpc
from pwm.game.global_inventory import parse_bag
from pwm.game.global_missions import parse_missions


class Contribution(Model):
    """One material delivery advancing an existing chapter threshold."""

    id: Id
    material: Id
    count: Id


class Lesson(Model):
    """Local source for the first artifact when no loot pool is installed."""

    pack: Id
    artifact: Id
    requirement: Id
    quality: Id
    base_level: Id
    capacity: Id


class Reception(Model):
    """An actor instance and the lower terrace fallback for an unreachable native contact."""

    server_id: Id
    fallback: Point


class Barrier(Model):
    """Authored rules for one connected construction and equipment chapter."""

    victory: Id
    message: Id
    improvement: Id
    onward: Annotated[list[Id], Field(min_length=2, max_length=2)]
    radius: Annotated[FiniteFloat, Field(gt=0)]
    contributions: Annotated[list[Contribution], Field(min_length=1)]
    receptions: Annotated[list[Reception], Field(min_length=2, max_length=2)]
    lesson: Lesson

    @property
    def chain(self):
        """Return the full sequence from the victory through the two existing contacts."""
        return [self.victory, self.message, *(c.id for c in self.contributions), self.improvement, *self.onward]

    @property
    def ids(self):
        """Return only the new server missions."""
        return {self.improvement, *(c.id for c in self.contributions)}

    @model_validator(mode="after")
    def check_identifiers(self) -> Self:
        """Keep mission and actor assignments unique."""
        if len(set(self.chain)) != len(self.chain) or len({r.server_id for r in self.receptions}) != 2:
            raise ValueError("Barrier receipts and actor instances must be distinct")
        return self


def check_chain(previous, key, link, logic, row, rule, automatic):
    """Verify a single forward link and the reverse numeric prerequisite.

    Args:
        previous: Required prior receipt.
        key: Current mission ID.
        link: Client flag, outgoing links and type pair of the previous row.
        logic: Expected previous objective type.
        row: Mounted flags and selectors for the current mission.
        rule: Numeric admission row for the current mission.
        automatic: Whether this step must follow its predecessor automatically in the source.

    Returns:
        Native minimum character level.

    Raises:
        ValueError: A link, gate, flag or selector has changed.
    """
    if (
        link != (False, {"NextMisID0": key}, (3, logic))
        or [i for i in rule["m_PreMisIDOr"] if i > 0] != [previous]
        or any(i > 0 for name in ("m_PreMisIDAnd", "m_PreMisIDNot") for i in rule.get(name, ()))
        or rule["m_LowLevel"] <= 0
        or rule["m_IsLoop"] not in (-1, 0)
        or int(row["AutoAccept"]) != int(automatic)
        or int(row["AutoComit"])
        or any(int(row[k]) > 0 for k in ("LogicID1", "LogicID2"))
    ):
        raise ValueError(f"Unexpected chapter link or admission for mission {key}")
    return rule["m_LowLevel"]


def check_stock(contributions, offers):
    """Price the complete material list from single-unit silver offers.

    Args:
        contributions: Ordered donation contracts.
        offers: Active world shop entries keyed by slot.

    Returns:
        Cost in silver before any reward is paid.

    Raises:
        ValueError: A material has no deterministic source.
    """
    total = 0
    for step in contributions:
        prices = [
            offer["price"]
            for offer in offers.values()
            if offer["id"] == step.material and offer["currency"] == 0 and offer["quantity"] == 1 and offer["price"] > 0
        ]
        if len(prices) != 1:
            raise ValueError(f"Expected one silver offer for material {step.material}")
        total += step.count * prices[0]
    return total


def lesson_source(lesson, minimum, artifact, pack, level, gain):
    """Build the rating source from the numeric skill, gear gate and bound pack.

    Args:
        lesson: Authored pack selection.
        minimum: Artifact unlock level.
        artifact: Native artifact definition.
        pack: Native pack item metadata.
        level: Character level required by the mission.
        gain: Positive increment required by the objective.

    Returns:
        Artifact profile which the acceptance item can unlock and equip.

    Raises:
        ValueError: The artifact is unavailable or cannot increase the rating sufficiently.
    """
    if (
        not 0 < minimum <= level
        or not 0 < gain <= artifact["m_SkillCombat"]
        or artifact["m_SkillId"] <= 0
        or not pack["m_IsChest"]
        or not pack["m_CanUse"]
        or pack["m_BindType"] != 1
        or pack["m_MinLevelRequire"] > level
    ):
        raise ValueError("Missing or unusable rating lesson source")
    row = {
        "minimum_level": minimum,
        "color": artifact["m_BaseColor"],
        "equipped_rating": artifact["m_SkillCombat"],
        "quality": lesson.quality,
        "base_level": lesson.base_level,
        "acquisition_material": {"item_id": lesson.pack, "position": 0},
    }
    return {"capacity": lesson.capacity, "artifacts": {str(lesson.artifact): row}}


def catalog(root, tables, pack, plan, professions):
    """Match the construction steps to the mounted links, limits and reward bundles.

    Args:
        root: Mounted release.
        tables: Numeric tables selected for this release.
        pack: Checked chapter configuration.
        plan: Localized target classification and fallback payment rules.
        professions: Profession indices in this world.

    Returns:
        Payment and level by ID, the rating increment and artifact support.

    Raises:
        ValueError: A selector, threshold or class-specific condition is unsupported.
    """
    sources, links = read_mission_server_rows(root), read_mission_links(root)
    goals = {key: goal for goal in plan.goals for key in goal.ids}
    types = {pack.victory: 2, pack.message: 3, pack.improvement: 8, **dict.fromkeys(pack.onward, 3)}
    types.update(dict.fromkeys((step.id for step in pack.contributions), 47))
    automatic = {c.id for c in pack.contributions[1:]} | {pack.onward[0]}
    payments, levels = {}, {}
    for previous, key in zip(pack.chain, pack.chain[1:]):
        row = sources[key]
        limit = tables["MisLimit"][int(row["LimitID"])]
        levels[key] = check_chain(previous, key, links[previous], types[previous], row, limit, key in automatic)
        if links[key][0] or links[key][2] != (3, types[key]):
            raise ValueError(f"Unexpected barrier mission type for {key}")
        bonus = int(row["BonusID"])
        default = plan.payouts[goals[key].pay].model_dump(exclude_none=True)
        payments[key] = festival_rewards(bonus, tables["MisBonus"][bonus], professions, default)
    previous = 0
    for step in pack.contributions:
        goal = goals[step.id]
        if (
            goal.kind != "progress_threshold"
            or not goal.percent
            or goal.percent <= previous
            or int(sources[step.id]["LogicID0"]) != step.id
            or levels[step.id] != levels[pack.message]
            or step.material not in tables["CommonItem"]
        ):
            raise ValueError(f"Unverified barrier threshold or material for {step.id}")
        previous = goal.percent
    improvement = pack.improvement
    selector = int(sources[improvement]["LogicID0"])
    counts = progress_counts(root, {improvement})[improvement]
    if (
        previous != 100
        or goals[improvement].kind != "increase_rating"
        or tables["MisLevelUp"][selector]["m_MisTraceType"] != 0
        or len(counts) != 1
    ):
        raise ValueError("The completed shelter must lead to one rating objective")
    lesson = pack.lesson
    source = lesson_source(
        lesson,
        tables["GodWeaponPre"][lesson.requirement]["m_PreLv"],
        tables["GodWeaponBase"][lesson.artifact],
        tables["CommonItem"][lesson.pack],
        levels[improvement],
        counts[0],
    )
    return payments, levels, counts[0], source


def contacts(root, pack, scenes):
    """Use the elder's existing desk and two reachable Etherblade recipients.

    Args:
        root: Mounted release.
        pack: Authored reception rules.
        scenes: Current scenes keyed by class.

    Returns:
        Contact mappings for the elder and both later actors, plus any new actors.

    Raises:
        ValueError: A contact changed identity, is already occupied or has no checked route.
    """
    first = pack.contributions[0].id
    markers = read_mission_contacts(root, {pack.message, first, *pack.onward})
    origin = markers[pack.message]
    city, elder_id = int(origin["ComitNpcSceneID"]), int(origin["ComitNpcDataID"])
    if (city, elder_id) != (int(markers[first]["AceptNpcSceneID"]), int(markers[first]["AceptNpcDataID"])):
        raise ValueError("The barrier must start at the NPC receiving the victory report")
    (elder,) = (n for n in scenes[city].npcs if n.data_id == elder_id and n.force == 1)
    check_approach(scenes[city], tuple(elder.position), pack.radius)
    elder_contact = contact(elder, pack.radius)
    models = [int(markers[n]["ComitNpcDataID"]) for n in pack.onward]
    attrs = localized_rows(root, "NpcAttr", set(models), ("Level", "ForceId", "CombatNPC", "DialogRadius"))
    scene_id = int(markers[pack.onward[0]]["ComitNpcSceneID"])
    scene = scenes[scene_id]
    if int(markers[pack.onward[1]]["AceptNpcDataID"]) != models[0]:
        raise ValueError("The two onward conversations no longer share their contact")
    actors, recipients = [], []
    for key, model, reception in zip(pack.onward, models, pack.receptions, strict=True):
        marker, data = markers[key], attrs[model]
        if (
            int(marker["ComitNpcSceneID"]) != scene_id
            or int(data["ForceId"]) != 1
            or int(data["CombatNPC"])
            or any(n.server_id == reception.server_id or n.data_id == model for n in scene.npcs)
        ):
            raise ValueError(f"Unsupported chapter contact for {key}")
        radius = float(data["DialogRadius"])
        try:
            point = grounded_position(scene, dictionary_point(marker, "Comit"))
            check_approach(scene, point, radius)
        except ValueError:
            point = grounded_position(scene, reception.fallback)
            check_approach(scene, point, radius)
        actor = SceneNpc(reception.server_id, model, point, int(data["Level"]), 1)
        actors.append(actor)
        recipients.append(contact(actor, radius))
    return (city, elder_contact), (scene_id, recipients), {scene_id: actors}


def contracts(pack, resolved, central, onward):
    """Emit the rewired reports and all new delivery and equipment contracts.

    Args:
        pack: Chapter settings.
        resolved: Validated payments, levels, gain and equipment source.
        central: Existing public city and elder.
        onward: Destination city and its accessible speakers.

    Returns:
        Ordinary server quest records in dependency order.
    """
    payments, levels, gain, _ = resolved
    city, desk = central
    destination, speakers = onward
    rows = {}
    for previous, key in zip(pack.chain, pack.chain[1:]):
        rows[key] = {
            "mission_id": key,
            "prerequisite_id": previous,
            "scene_class": city,
            "npc": desk,
            "turn_in_npc": desk,
            "access": {"min_level": levels[key]},
            **payments[key],
        }
    rows[pack.message]["action"] = {"speak": True}
    for index, step in enumerate(pack.contributions):
        row = rows[step.id]
        if index:
            del row["access"]
            rows[pack.contributions[index - 1].id]["auto_accept_next"] = step.id
        row["action"] = {
            "item_operation": {
                "kind": "deliver",
                "item_id": step.material,
                "count": step.count,
                "source_id": desk["data_id"],
                "issue_at_accept": False,
                "count_by": "items",
            }
        }
    rows[pack.improvement].update(
        action={"increase_rating": gain},
        entry_items=[{"item_id": pack.lesson.pack, "quantity": 1}],
        can_abandon=False,
    )
    for key, speaker in zip(pack.onward, speakers, strict=True):
        rows[key].update(scene_class=destination, action={"speak": True}, npc=speakers[0], turn_in_npc=speaker)
    return rows


def attach(configs, policy, apk, schema, output, bag_output):
    """Extend the mounted trade world while preserving all unrelated contracts.

    Args:
        configs: Input profile layers, world owner first.
        policy: Chapter settings next to the balance plan.
        apk: Local numeric table source.
        schema: Numeric field description.
        output: Destination of the extended world.
        bag_output: Destination for added rewards and the bound artifact pack.

    Returns:
        New receipts, resulting size and total silver cost of construction.

    Raises:
        ValueError: A source, edited predecessor or staged profile conflicts with the chapter.
    """
    if output == bag_output or any(p in configs or p.exists() for p in (output, bag_output)):
        raise ValueError("Choose distinct new world and bag outputs")
    pack = Barrier.model_validate(read_profile_document(policy))
    plan = BalancePlan.model_validate(read_profile_document(policy.with_name("quest-balance.toml")))
    launch, primary, options = load_profile(configs)
    scenes = {s.class_id: s for s in (primary, *options["extra_scenes"])}
    before = parse_missions(options["quest"])
    existing = {pack.message, *pack.onward}
    if (
        pack.victory not in before
        or pack.ids & before.keys()
        or options.get("artifacts") is not None
        or any(key not in before or not before[key].speak or before[key].auto_accept_next for key in existing)
    ):
        raise ValueError("Expected the earlier victory, three provisional reports and no existing artifact catalog")
    root = Path(launch["game_profession_cdn_root"])
    names = ("MisLimit", "MisBonus", "MisLevelUp", "CommonItem", "GodWeaponBase", "GodWeaponPre")
    tables = {k: v[0] for k, v in load_tables(apk, schema.read_text(encoding="utf-8-sig"), names).items()}
    resolved = catalog(root, tables, pack, plan, {i for i, _ in options["creation_models"]})
    world = relocate_document(configs[0], output.parent, arguments=launch)
    price = check_stock(pack.contributions, world["economy"]["shop"])
    with cache_route_searches():
        central, onward, actors = contacts(root, pack, scenes)
    append_scene_actors(world, actors)
    profiles = world["scenario"]["profiles"]
    profiles["artifacts"] = resolved[3]
    rows = contracts(pack, resolved, central, onward)
    items = {pack.lesson.pack} | {item["item_id"] for row in rows.values() for item in row.get("items", ())}
    indexed = {row["mission_id"]: i for i, row in enumerate(profiles["quest"])}
    for key, row in rows.items():
        if key in existing:
            profiles["quest"][indexed[key]] = tomlkit.item(row)
        else:
            profiles["quest"].append(tomlkit.item(row))
    profiles["quest"] = order_quests(profiles["quest"])
    with ExitStack() as stack:
        _, staged = stage_companions(stack, configs, {"bag": bag_output}, profiles, [], items)
        layer = stack.enter_context(staged_toml(output, world))
        _, _, loaded = load_profile([layer, *configs[1:]])
        parsed = parse_missions(loaded["quest"])
        if parsed.keys() != before.keys() | pack.ids or any(parsed[k] != before[k] for k in before.keys() - existing):
            raise ValueError("The barrier changed an unrelated chapter")
        ArtifactPack.parse(loaded["artifacts"], parse_bag(loaded["bag"]))
        profiles["bag"] = str(bag_output)
        layer = stack.enter_context(staged_toml(output, world))
        publish_profiles((*staged, (layer, output)))
    return {"added": sorted(pack.ids), "ordinary": len(parsed), "materials_silver": price}


def main():
    """Compile the chapter against explicit world, balance and release files."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="World owner first, then support")
    for option in ("pack", "apk", "schema", "output", "bag-output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args()
    with cache_catalog_reads():
        result = attach(
            [c.resolve() for c in args.config],
            args.pack,
            args.apk,
            args.schema,
            args.output.resolve(),
            args.bag_output.resolve(),
        )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
