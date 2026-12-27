"""Exercise mounted route evidence without mixing saved facts or scene assignments."""

from dataclasses import replace

from quest_profile_routes import changed_rules, trace_route

from pwm.db.missions import ACCEPTED, COMPLETED
from pwm.game.global_game import Scene
from pwm.game.global_missions import MissionClientAccept, MissionNpc, MissionProfile

CITY = Scene(11, (0.25, 2.5, 0.25))
SHORE = Scene(38, (0.25, 2.5, 0.25))
SCENES = {scene.class_id: scene for scene in (CITY, SHORE)}


def test_profile_route_tracks_automatic_and_client_accepts_without_a_fake_walk():
    """Automatically accepted and client-only entries retain their actual scene and mode."""
    first = MissionProfile(11, 7100, None, None, None, 2, None, auto_accept_next=7101)
    second = MissionProfile(11, 7101, None, None, None, 0, 7100)
    third = MissionProfile(38, 7102, None, None, None, 10, 7101, client_accept=MissionClientAccept(71020, 1, 0))
    quests = {q.mission_id: q for q in (first, second, third)}
    trace = trace_route(quests, SCENES, (7100, 7101, 7102), 11, {7100: COMPLETED})
    assert [row["admission"]["kind"] for row in trace["steps"]] == ["saved_completion", "automatic", "client"]
    assert trace["steps"][1]["admission"]["mission_id"] == 7100
    assert trace["first_unverified"] == {"mission_id": 7102, "reason": "public_transfer_unverified", "from_scene": 11, "to_scene": 38}


def test_paired_mission_witness_names_the_other_active_role():
    """An eligible saved role alone cannot stand in for its simultaneous companion."""
    one = MissionProfile(11, 7100, None, None, None, 2, None, paired_mission_id=7101)
    other = replace(one, mission_id=7101, paired_mission_id=7100)
    evidence = trace_route({7100: one, 7101: other}, SCENES, (7100,), 11, {7100: ACCEPTED, 7101: ACCEPTED})
    requirement = evidence["steps"][0]["requirements"][0]
    assert requirement == {"kind": "other_active_role", "mission_id": 7101, "stage": ACCEPTED}


def test_changed_rules_marks_effective_npc_contact_and_roster_binding():
    """See mounted differences even when the ordinary mission ID is unchanged."""
    quest = MissionProfile(11, 7100, MissionNpc(900, 11, None), None, None, 0, None)
    other = MissionProfile(11, 7101, None, None, None, 0, None)
    before = {7100: quest, 7101: other}
    after = {7100: replace(quest, npc=MissionNpc(901, 11, None)), 7101: other}
    old_targets = {7101: [{"hp": 20}]}
    new_targets = {7101: [{"hp": 60}]}
    changes = changed_rules(before, after, before_targets=old_targets, after_targets=new_targets)
    assert changes == {7100: ["mission_rule"], 7101: ["combat"]}



def test_a_followup_still_active_can_block_an_independent_report():
    """Track automatically enrolled work even outside the selected payout path."""
    root = MissionProfile(11, 7100, None, None, None, 2, None, auto_accept_next=7101)
    automatic = MissionProfile(11, 7101, None, None, None, 0, 7100)
    target = MissionProfile(11, 7102, None, None, None, 1, 7100, excluded_missions=(7101,))
    missions = {q.mission_id: q for q in (root, automatic, target)}
    trace = trace_route(missions, SCENES, (7100, 7102), 11, {})
    assert trace["first_unverified"] == {
        "mission_id": 7102, "reason": "active_automatic_exclusion", "active_missions": [7101]
    }
