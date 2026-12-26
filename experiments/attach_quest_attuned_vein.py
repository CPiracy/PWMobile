"""Attach the cultivation report and ground survey after the equipment lesson."""

import argparse
import json
from pathlib import Path

from acceptance_navigation import route_to
from attach_quest_attuned import contact, native_bonus
from attach_quest_dialogues import attach_quests
from attach_quest_progression_levels import grounded_position
from audit_mission_limits import load_tables
from pwm.config.base import Model, read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads, read_mission_links
from pwm.config.mission_cultivation import resolve_cultivation
from pwm.config.mission_levels import LEVEL_PATTERNS, parse_level_threshold, read_level_text
from pwm.config.profile_fields import Distance, Id, Point
from pwm.config.scenario import resolve_scenario
from pwm.game.global_missions import MissionArea


class VeinRoute(Model):
    """Verified prerequisites and the authored public interaction point."""

    socket_mission: Id
    report_mission: Id
    survey_mission: Id
    trial_mission: Id
    rank_id: Id
    cultivation: Id
    minimum_level: Id
    radius: Distance
    position: Point


def followups(policy, scenes, previous, rewards):
    """Build two independent objectives at a reachable contact and nearby ground."""
    lesson = previous.get(policy.socket_mission)
    if lesson is None or lesson.item_operation is None or lesson.item_operation.kind != "socket":
        raise ValueError("The prerequisite must be a mounted socket lesson")
    giver = lesson.turn_in_npc
    trial = previous.get(policy.trial_mission)
    if giver is None or trial is None or trial.copy_scene is None or trial.scene_class != giver.scene_class:
        raise ValueError("The lesson must share a public map with the mounted rank trial")
    scene = scenes[giver.scene_class]
    matches = [actor for actor in scene.npcs if actor.data_id == giver.data_id and giver.area.contains(actor.position)]
    if len(matches) != 1:
        raise ValueError("The socket instructor must have a unique reachable actor")
    actor = matches[0]
    site = grounded_position(scene, policy.position)
    route_to(scene, actor.position, MissionArea(site, policy.radius), require_step=True, dry_only=True)
    npc = contact(actor, giver.area.radius)
    return [
        {
            "mission_id": policy.report_mission,
            "scene_class": scene.class_id,
            "prerequisite_id": policy.socket_mission,
            "npc": npc,
            "action": {"reach_cultivation": policy.cultivation, "cultivation_trial_id": policy.trial_mission},
            **rewards[policy.report_mission],
        },
        {
            "mission_id": policy.survey_mission,
            "scene_class": scene.class_id,
            "prerequisite_id": policy.report_mission,
            "npc": npc,
            "access": {"min_level": policy.minimum_level},
            "action": {"position": list(site), "radius": policy.radius, "requires_interaction": True},
            **rewards[policy.survey_mission],
        },
    ]


@cache_catalog_reads()
def attach(configs, policy, apk, schema, output):
    """Verify the mounted native stage links and add only their reviewed rules."""
    root = Path(resolve_scenario(ConfigFiles.load(configs))["game_profession_cdn_root"])
    tables = {
        key: values
        for key, (values, _) in load_tables(
            apk, schema.read_text(encoding="utf-8-sig"), ("MisBase", "MisBonus", "MisLevelUp")
        ).items()
    }
    report, survey = policy.report_mission, policy.survey_mission
    links = read_mission_links(root)
    rank = resolve_cultivation(root, {report}, catalog=links, fallback={report: policy.rank_id})[report]
    goal = tables["MisLevelUp"][tables["MisBase"][survey]["m_LogicID"][0]]
    if (
        rank["status"] != "ready"
        or rank["min_level"] != policy.cultivation
        or rank["parent"] != policy.socket_mission
        or links[report][1].get("NextMisID0") != survey
        or links[survey][0]
        or links[survey][2] != (2, 8)
        or goal["m_MisTraceType"] != 2
        or any(
            parse_level_threshold(locale, read_level_text(root, locale, {survey})[survey]) != (0, policy.minimum_level)
            for locale in LEVEL_PATTERNS
        )
    ):
        raise ValueError("The native equipment follow-ups or their thresholds changed")
    rewards = {
        report: native_bonus(report, tables, award_experience=False),
        survey: native_bonus(survey, tables, award_experience=True),
    }
    return attach_quests(
        configs,
        output,
        lambda scenes, previous: followups(policy, scenes, previous, rewards),
        "Includes the authored cultivation report and separate level-gated ground survey.",
        with_previous=True,
    )


def main(argv=None):
    """Write a new launch profile beside the original world."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="World first, then launch support")
    for name in ("pack", "apk", "schema", "world-output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args(argv)
    result = attach(
        [path.resolve() for path in args.config],
        VeinRoute.model_validate(read_profile_document(args.pack)),
        args.apk,
        args.schema,
        args.world_output.resolve(),
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
