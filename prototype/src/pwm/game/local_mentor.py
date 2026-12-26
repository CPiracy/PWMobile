"""Authorize local mentorship actions and hand accepted offers to native quests."""

import re

from pwm.db import mentoring
from pwm.db import missions as mission_store
from pwm.db.accounts import character_owner
from pwm.db.roles import owned_role
from pwm.game import global_mentor_results
from pwm.game.global_world_time import world_day
from pwm.game.local_rules import require

REQUEST_KEY = re.compile(r"[A-Za-z0-9_.-]{1,64}")
FIELDS = {
    "invite": {"apprentice_id", "request_key"},
    "consent": {"relationship_id"},
    "close": {"relationship_id"},
    "offer": {"relationship_id", "mission_id", "request_key"},
    "enroll": {"offer_id"},
}


def _validate(body):
    """Keep local board commands separate from native game frames."""
    action = body.get("action") if isinstance(body, dict) else None
    require(isinstance(action, str) and action in FIELDS, "invalid_mentor_action", 400)
    require(body.keys() == FIELDS[action] | {"action"}, "invalid_mentor_action", 400)
    for key in FIELDS[action]:
        value = body[key]
        valid = (
            isinstance(value, str) and REQUEST_KEY.fullmatch(value)
            if key == "request_key"
            else type(value) is int and 0 < value < 2**31
        )
        require(valid, "invalid_mentor_action", 400)
    return action


def _mentor_eligible(database, policy, role):
    """Check the configured ordinary level and earned quest before publication."""
    return role["level"] >= policy.mentor_min_level and (
        policy.mentor_prerequisite is None
        or mission_store.mission_stage(database, role["id"], policy.mentor_prerequisite) == mission_store.TURNED_IN
    )


def _offer_task(database, game, policy, body, pair, role):
    """Publish a still available assignment to the apprentice of this mentor.

    Args:
        database: Transaction containing both the relationship and offers.
        game: Active world and mission catalog.
        policy: Opt-in mentor board rules.
        body: Validated command naming the assignment and request key.
        pair: Relationship selected by the mentor.
        role: Authenticated mentor.

    Raises:
        RuleError: The actor, relationship or assignment is ineligible.
    """
    require(pair.mentor_id == role["id"] and pair.status == "active", "mentor_relationship_unavailable")
    require(_mentor_eligible(database, policy, role), "mentor_ineligible")
    mission_id = body["mission_id"]
    require(
        mission_id in policy.missions
        and mission_id in game.missions
        and _assignment_available(
            database, game.missions[mission_id], pair.apprentice_id, world_day(game.world.clock())
        ),
        "mentor_task_unavailable",
    )
    require(mentoring.publish(database, pair, mission_id, body["request_key"]), "mentor_task_unavailable")


def _enroll_task(database, game, policy, body, role, account_id):
    """Enroll an authorized offer and re-open a paid daily quest when eligible.

    Args:
        database: Transaction that saves the enrollment and quest together.
        game: Active world and mission catalog.
        policy: Opt-in mentor board rules.
        body: Validated command naming the live proposal.
        role: Authenticated apprentice.
        account_id: Account expected to own the apprentice.

    Raises:
        RuleError: The active offer is unavailable or the quest cannot be accepted.
    """
    proposal = mentoring.offer(database, body["offer_id"])
    require(
        proposal is not None
        and proposal.apprentice_id == role["id"]
        and proposal.status == "offered"
        and proposal.mission_id in policy.missions,
        "mentor_task_unavailable",
    )
    pair = mentoring.relationship(database, proposal.relationship_id)
    quest = game.missions.get(proposal.mission_id)
    require(pair is not None and pair.status == "active" and quest is not None, "mentor_task_unavailable")
    require(
        _assignment_available(database, quest, role["id"], world_day(game.world.clock())),
        "mentor_task_unavailable",
    )
    require(mentoring.enroll(database, proposal.id), "mentor_task_unavailable")
    require(
        game.change_mission(account_id, role["id"], quest, commit=False, database=database),
        "mentor_task_cannot_be_accepted",
    )
    require(
        global_mentor_results.begin(database, quest, proposal, role["id"]),
        "mentor_task_cannot_be_accepted",
    )


def _assignment_available(database, quest, apprentice_id, day):
    """Check whether an ordinary or settled daily assignment can be taken.

    Args:
        database: Transaction inspecting progress and paid attempts.
        quest: Assignment under consideration.
        apprentice_id: Role receiving the assignment.
        day: Current world-day key.

    Returns:
        Whether a new attempt may be started.
    """
    if quest.repeat_daily:
        return mission_store.can_start_daily(database, apprentice_id, quest.mission_id, day)
    return mission_store.mission_stage(database, apprentice_id, quest.mission_id) is None


def apply(database, game, policy, account_id, role_id, body=None):
    """Return owned board state, optionally after one operation in the caller's transaction.

    An enrollment rolls back with its ordinary mission if the contact or another
    admission requirement is no longer available.
    """
    role = owned_role(database, account_id, role_id)
    require(role is not None, "character_not_found", 404)
    if body is None:
        return mentoring.snapshot(database, role_id)

    action = _validate(body)
    if action == "invite":
        apprentice_id = body["apprentice_id"]
        target_account = character_owner(database, apprentice_id)
        require(target_account is not None and target_account != account_id, "mentor_apprentice_unavailable")
        require(
            owned_role(database, target_account, apprentice_id) is not None
            and _mentor_eligible(database, policy, role),
            "mentor_ineligible",
        )
        require(mentoring.invite(database, role_id, apprentice_id, body["request_key"]), "mentor_invite_unavailable")
    elif action == "enroll":
        _enroll_task(database, game, policy, body, role, account_id)
    else:
        pair = mentoring.relationship(database, body["relationship_id"])
        require(
            pair is not None and role_id in (pair.mentor_id, pair.apprentice_id) and pair.status != "closed",
            "mentor_relationship_unavailable",
        )
        if action == "offer":
            _offer_task(database, game, policy, body, pair, role)
        else:
            if action == "consent":
                require(pair.status == "pending" and role_id == pair.apprentice_id, "mentor_invite_unavailable")
            updated = "active" if action == "consent" else "closed"
            require(
                mentoring.change_relationship(database, pair.id, pair.status, updated),
                "mentor_relationship_unavailable",
            )
    return mentoring.snapshot(database, role_id)


def validate(policy, missions, scenes):
    """Validate mentor battles and skill assignments at their public contact.

    Args:
        policy: Opt-in authored mentor board.
        missions: Active ordinary quests indexed by ID.
        scenes: Mounted scenes indexed by class.

    Raises:
        ValueError: An offer lacks a supported personal objective or public hand-in.
    """
    results = [mission for mission in missions.values() if mission.mentor_result is not None]
    offers = set(policy.missions) if policy is not None else set()
    if any(mission.mission_id not in offers for mission in results) or len(results) != len(
        {mission.mentor_result.kind for mission in results}
    ):
        raise ValueError("Each game result requires one enrolled mentor objective")
    if policy is None:
        return
    implicit = {child for mission in missions.values() for child in (*(mission.choice or ()), mission.auto_accept_next)}
    for mission_id in offers:
        mission = missions.get(mission_id)
        scene = scenes.get(mission.scene_class) if mission else None
        skill_assignment = (
            mission is not None
            and mission.item_operation is not None
            and mission.item_operation.kind in ("craft", "dig_treasure", "fish")
        )
        personal_battle = mission is not None and mission.loot is not None and mission.loot.personal_targets
        result_assignment = mission is not None and mission.mentor_result is not None
        if (
            not (skill_assignment or personal_battle or result_assignment)
            or mission.repeat_daily
            and not (skill_assignment or result_assignment)
            or mission_id in implicit
            or mission.npc is None
            or mission.turn_in_npc is None
            or mission.start_professions
            or mission.client_accept
            or mission.turn_in_on_defeat
            or mission.abandonable
            or mission.move_recipient
            or mission.temporary_report
            or scene is None
            or not scene.supports_public_return
            or mission.npc.scene_class != scene.class_id
            or mission.turn_in_npc.scene_class != scene.class_id
        ):
            raise ValueError(f"Mentor task {mission_id} requires a supported public objective and manual hand-in")
    if policy.mentor_prerequisite is not None and (
        policy.mentor_prerequisite not in missions or policy.mentor_prerequisite in offers
    ):
        raise ValueError("The mentor prerequisite must be a distinct configured quest")
