"""Credit committed game results to opted-in mentor assignments."""

from pwm.db import guild, missions
from pwm.db import mentor_results as store
from pwm.game.global_world_time import world_day

GUILD_COMMISSION = "guild_commission"
CRAZY_STONE = "crazy_stone"


def begin(database, quest, proposal, role_id):
    """Open result tracking only under the learner's current enrolled offer.

    Args:
        database: Write transaction enrolling the learner.
        quest: Draft assignment, which may have no result objective.
        proposal: Active offer confirmed by the learner.
        role_id: Learner accepting the assignment.

    Returns:
        Whether the required admission proof could be recorded.
    """
    spec = quest.mentor_result
    if spec is None:
        return True
    member = guild.membership(database, role_id) if spec.kind == GUILD_COMMISSION else None
    if spec.kind == GUILD_COMMISSION and (member is None or member["membership_id"] is None):
        return False
    store.open_attempt(database, proposal, member["membership_id"] if member is not None else None)
    return True


def claimable(database, role_id, quest, day):
    """Protect hand-in with the exact enrollment, calendar day and guild token.

    Args:
        database: Transaction settling the source-bearing objective.
        role_id: Apprentice requesting the payout.
        quest: Accepted result objective.
        day: Current world-day key.

    Returns:
        Whether the learner can claim the recorded objective.
    """
    attempt = store.current_attempt(database, role_id, quest.mission_id)
    if attempt is None or day < attempt["accepted_day"]:
        return False
    if quest.mentor_result.kind != GUILD_COMMISSION:
        return True
    member = guild.membership(database, role_id)
    return member is not None and member["membership_id"] == attempt["guild_membership"]


def record(game, database, role_id, kind, result_key):
    """Deliver one committed source outcome to its eligible current objective.

    Call from the transaction that already verifies and saves the real source
    result. A recorded result remains spent even if it originally had no
    open assignment. Send returned updates only after the transaction commits.

    Args:
        game: Active world and configured result objectives.
        database: Write transaction holding the actual source result.
        role_id: Character who earned the result.
        kind: Source category recognized by the profile.
        result_key: Stable positive integer ID of the actual source result.

    Returns:
        Zero or one triples of mission ID, count and completion flag.

    Raises:
        ValueError: The kind or result identity is unsupported.
    """
    if kind not in (GUILD_COMMISSION, CRAZY_STONE) or type(result_key) is not int or not 0 < result_key < 2**63:
        raise ValueError("A mentor game result requires a known source and positive integer identity")
    quest = game.mentor_result_quests.get(kind)
    if quest is None and (game.guild_commissions is None or kind != GUILD_COMMISSION):
        return ()
    day = world_day(game.world.clock())
    member = guild.membership(database, role_id) if kind == GUILD_COMMISSION else None
    if kind == GUILD_COMMISSION and (member is None or member["membership_id"] is None):
        return ()
    if store.save_result(database, role_id, kind, result_key, day, member) is None:
        return ()
    if quest is None or not claimable(database, role_id, quest, day):
        return ()
    progress = missions.credit_objective(database, role_id, quest.mission_id, 1, quest.mentor_result.count)
    return () if progress is None else ((quest.mission_id, progress[0], progress[1] == missions.COMPLETED),)
