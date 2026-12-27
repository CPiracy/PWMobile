"""Persist per-character mission progress and deadlines in the world transaction."""

import json

from sqlalchemy import (
    REAL,
    CheckConstraint,
    ForeignKey,
    String,
    UniqueConstraint,
    case,
    delete,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base, Character
from pwm.db.errors import IntegrityError
from pwm.db.query import add_column, change_one, create_table, execute, run_ddl, table_columns, table_exists, upsert
from pwm.db.roles import Role

ACCEPTED = 1
COMPLETED = 2
TURNED_IN = 3


class Progress(Base):
    """Keep stage, objective counts and instance timers with the same mission."""

    __tablename__ = "global_missions"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    mission_id: Mapped[int] = mapped_column(CheckConstraint("mission_id BETWEEN 1 AND 8191"), primary_key=True)
    stage: Mapped[int] = mapped_column(CheckConstraint("stage BETWEEN 1 AND 3"))
    loot_count: Mapped[int] = mapped_column(CheckConstraint("loot_count BETWEEN 0 AND 2147483647"), server_default="0")
    copy_event: Mapped[int] = mapped_column(CheckConstraint("copy_event >= 0"), server_default="0")
    dialogue_visit: Mapped[str | None]
    timer_deadline: Mapped[float | None] = mapped_column(REAL)
    copy_result_until: Mapped[int | None]
    copy_deadline: Mapped[int | None]
    arrival_scene: Mapped[int | None]
    arrival_origin: Mapped[str | None]
    arrival_acknowledged: Mapped[bool | None]
    selected_successor: Mapped[int | None] = mapped_column(CheckConstraint("selected_successor BETWEEN 1 AND 8191"))
    selected_option: Mapped[int | None] = mapped_column(CheckConstraint("selected_option BETWEEN 0 AND 1"))
    selected_deltas: Mapped[str | None]
    reward_item_guid: Mapped[int | None] = mapped_column(CheckConstraint("reward_item_guid > 0"))
    refined_item_guid: Mapped[int | None] = mapped_column(CheckConstraint("refined_item_guid > 0"))
    verified_refinement_rank: Mapped[int | None] = mapped_column(CheckConstraint("verified_refinement_rank > 0"))
    rating_target: Mapped[int | None] = mapped_column(CheckConstraint("rating_target BETWEEN 1 AND 2147483647"))


class PickupReceipt(Base):
    """Persist distinct mission pickups independently of the visible quest stage."""

    __tablename__ = "global_mission_pickups"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    pickup_mission_id: Mapped[int] = mapped_column(
        CheckConstraint("pickup_mission_id BETWEEN 1 AND 8191"), primary_key=True
    )
    object_id: Mapped[int] = mapped_column(CheckConstraint("object_id > 0"), primary_key=True)
    definition: Mapped[str]


class AreaReceipt(Base):
    """Persist a verified objective area without creating client mission progress."""

    __tablename__ = "global_mission_area_receipts"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    area_mission_id: Mapped[int] = mapped_column(
        CheckConstraint("area_mission_id BETWEEN 1 AND 8191"), primary_key=True
    )
    target_index: Mapped[int] = mapped_column(CheckConstraint("target_index BETWEEN 0 AND 2"), primary_key=True)
    definition: Mapped[str]


class ItemOperationReceipt(Base):
    """Ensure one confirmed item operation can affect a character's quests once."""

    __tablename__ = "global_mission_item_operations"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(8), primary_key=True)
    operation_id: Mapped[str] = mapped_column(String(128), primary_key=True)


class DailyAttempt(Base):
    """Keep admission and payout history independent of the current objective row."""

    __tablename__ = "global_mission_daily_attempts"
    __table_args__ = (UniqueConstraint("character_id", "mission_id", "paid_day"),)

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    mission_id: Mapped[int] = mapped_column(primary_key=True)
    accepted_day: Mapped[int] = mapped_column(primary_key=True)
    paid_day: Mapped[int | None]


MISSION_SCHEMA = create_table(Progress)
PICKUP_RECEIPT_SCHEMA = create_table(PickupReceipt)
AREA_RECEIPT_SCHEMA = create_table(AreaReceipt)
ITEM_OPERATION_SCHEMA = create_table(ItemOperationReceipt)
DAILY_ATTEMPT_SCHEMA = create_table(DailyAttempt)


def initialize_missions(database):
    """Upgrade prior saves without resetting progress or deadlines."""
    run_ddl(database, MISSION_SCHEMA)
    run_ddl(database, PICKUP_RECEIPT_SCHEMA)
    run_ddl(database, AREA_RECEIPT_SCHEMA)
    run_ddl(database, ITEM_OPERATION_SCHEMA)
    run_ddl(database, DAILY_ATTEMPT_SCHEMA)
    columns = table_columns(database, Progress.__tablename__)
    if "loot_count" not in columns:
        add_column(database, Progress.loot_count)
    if "copy_event" not in columns:
        add_column(database, Progress.copy_event)
    if "dialogue_visit" not in columns:
        add_column(database, Progress.dialogue_visit)
    if "timer_deadline" not in columns:
        add_column(database, Progress.timer_deadline)
    if "copy_deadline" not in columns:
        add_column(database, Progress.copy_deadline)
    if "copy_result_until" not in columns:
        add_column(database, Progress.copy_result_until)
    if "arrival_scene" not in columns:
        add_column(database, Progress.arrival_scene)
    if "arrival_origin" not in columns:
        add_column(database, Progress.arrival_origin)
    if "arrival_acknowledged" not in columns:
        add_column(database, Progress.arrival_acknowledged)
    if "selected_successor" not in columns:
        add_column(database, Progress.selected_successor)
    for name in (
        "reward_item_guid",
        "refined_item_guid",
        "verified_refinement_rank",
        "selected_option",
        "selected_deltas",
        "rating_target",
    ):
        if name not in columns:
            add_column(database, getattr(Progress, name))


def _key(role_id, mission_id):
    """Restrict one read or transition to a character and mission."""
    return (Progress.character_id == role_id) & (Progress.mission_id == mission_id)


def _active(role_id, mission_id):
    """Restrict story updates to an active mission."""
    return _key(role_id, mission_id) & (Progress.stage == ACCEPTED)


def _read(database, value, condition):
    """Return a single progress value or None when no mission matches."""
    row = execute(database, select(value).where(condition)).fetchone()
    return row[0] if row is not None else None


def mission_stage(database, role_id, mission_id):
    """Get the current state, including submitted missions."""
    return _read(database, Progress.stage, _key(role_id, mission_id))


def active_objective_count(database, role_id, mission_id):
    """Read the saved phase of an active objective, or None when it is inactive."""
    return _read(database, Progress.loot_count, _active(role_id, mission_id))


def first_unfinished_mission(database, mission_ids):
    """Find a saved ordinary mission that a replacement profile would strand.

    Args:
        database: Transaction used to validate the new profile.
        mission_ids: Ordinary mission IDs replaced by the new mechanics.
    Returns:
        The lowest unfinished mission ID, or None if switching is safe.
    """
    if not table_exists(database, Progress.__tablename__):
        return None
    statement = select(func.min(Progress.mission_id)).where(
        Progress.mission_id.in_(mission_ids), Progress.stage.in_((ACCEPTED, COMPLETED))
    )
    return execute(database, statement).scalar_one()


def accept(database, role_id, mission_id, stage, deadline, *, rating_target=None):
    """Preserve the initial objective, timer and rating threshold on duplicate acceptance.

    Args:
        database: Transaction recording acceptance.
        role_id: Character starting the objective.
        mission_id: Mission being accepted.
        stage: Initial accepted or completed state.
        deadline: Optional absolute timer deadline.
        rating_target: Absolute rating to reach for a relative increase.

    Returns:
        True only for a newly persisted mission.
    """
    row = upsert(database, Progress).values(
        character_id=role_id, mission_id=mission_id, stage=stage, timer_deadline=deadline, rating_target=rating_target
    )
    return execute(database, row.on_conflict_do_nothing(index_elements=["character_id", "mission_id"])).rowcount == 1


def complete_rating_gains(database, role_id, mission_ids, rating):
    """Latch eligible gains in the transaction changing the character's rating.

    Args:
        database: Write transaction for the equipment change.
        role_id: Owner of the changed equipment.
        mission_ids: Rating missions defined in the current world.
        rating: New server rating clamped to the displayed range.

    Returns:
        Mission IDs whose progress changed from accepted to completed.
    """
    change = (
        update(Progress.__table__)
        .where(
            Progress.character_id == role_id,
            Progress.mission_id.in_(mission_ids),
            Progress.stage == ACCEPTED,
            Progress.rating_target <= rating,
        )
        .values(stage=COMPLETED)
        .returning(Progress.mission_id)
    )
    return tuple(sorted(row[0] for row in execute(database, change)))


def _last_daily_attempt(database, role_id, mission_id):
    """Read the most recent attempt for one recurring objective.

    Args:
        database: Transaction containing current quest and reward history.
        role_id: Owner of the attempts.
        mission_id: Objective whose history is read.

    Returns:
        Its last accepted and paid day, or None without a recorded attempt.
    """
    attempt = DailyAttempt
    statement = (
        select(attempt.accepted_day, attempt.paid_day)
        .where(attempt.character_id == role_id, attempt.mission_id == mission_id)
        .order_by(attempt.accepted_day.desc())
        .limit(1)
    )
    return execute(database, statement).fetchone()


def current_daily_attempt(database, role_id, mission_id):
    """Return the accepted day of the current daily attempt, if recorded."""
    row = _last_daily_attempt(database, role_id, mission_id)
    return row[0] if row is not None else None


def _daily_reopens(stage, previous, day):
    """Compare progress and payout history against the current calendar boundary.

    Args:
        stage: Existing ordinary quest stage.
        previous: Last daily attempt and its optional payout.
        day: Current world-day key.

    Returns:
        Whether another attempt can be accepted.
    """
    if stage is None:
        return previous is None
    return stage == TURNED_IN and previous is not None and previous.paid_day is not None and day > previous.paid_day


def can_start_daily(database, role_id, mission_id, day, *, date_legacy=False):
    """Read daily assignment availability without creating an attempt.

    Args:
        database: Transaction checking existing progress and payouts.
        role_id: Character asking for a daily assignment.
        mission_id: Assignment under consideration.
        day: Current world-day key.
        date_legacy: Date a legacy payout when publishing availability in a write transaction.

    Returns:
        Whether the current slot can accept a new attempt.
    """
    stage = mission_stage(database, role_id, mission_id)
    previous = _last_daily_attempt(database, role_id, mission_id)
    if stage == TURNED_IN and previous is None and date_legacy:
        _record_legacy_daily_payout(database, role_id, mission_id, day)
    return _daily_reopens(stage, previous, day)


def _record_legacy_daily_payout(database, role_id, mission_id, day):
    """Start cooldown on the first observation of an undated legacy payout."""
    row = insert(DailyAttempt).values(character_id=role_id, mission_id=mission_id, accepted_day=day, paid_day=day)
    change_one(database, row, "Could not date the previously settled daily quest")


def daily_pool_available(database, role_id, mission_ids, day):
    """Allow a new attempt only after the pool's previous payout day.

    Args:
        database: Transaction holding ordinary progress and daily payout history.
        role_id: Owner of the attempts.
        mission_ids: Independent variants sharing one admission and payout limit.
        day: Current world-day key.

    Returns:
        Whether no variant remains active and no payout falls on or after today.
    """
    if any(stage != TURNED_IN for stage in access_stages(database, role_id, mission_ids).values()):
        return False
    pending = (
        select(DailyAttempt.mission_id)
        .where(
            DailyAttempt.character_id == role_id,
            DailyAttempt.mission_id.in_(mission_ids),
            DailyAttempt.paid_day >= day,
        )
        .limit(1)
    )
    return execute(database, pending).fetchone() is None


def start_daily_attempt(database, role_id, mission_id, day, *, reopen_abandoned=False):
    """Reserve a fresh daily attempt and replace only previously paid progress.

    A legacy paid quest without a date starts its cooldown on first evaluation.
    The caller stores its new ordinary progress in the same transaction.

    Args:
        database: Transaction recording ordinary quest acceptance.
        role_id: Owner of the assignment.
        mission_id: Opted-in daily objective.
        day: Current world-day key.
        reopen_abandoned: Allow a fresh acceptance after unpaid progress was removed.

    Returns:
        Whether a fresh attempt was reserved.

    Raises:
        IntegrityError: A required progress or attempt write failed.
    """
    stage = mission_stage(database, role_id, mission_id)
    previous = _last_daily_attempt(database, role_id, mission_id)
    row = insert(DailyAttempt).values(character_id=role_id, mission_id=mission_id, accepted_day=day)
    if stage == TURNED_IN and previous is None:
        _record_legacy_daily_payout(database, role_id, mission_id, day)
        return False
    abandoned = (
        reopen_abandoned
        and stage is None
        and previous is not None
        and previous.paid_day is not None
        and day > previous.paid_day
    )
    if not abandoned and not _daily_reopens(stage, previous, day):
        return False
    if stage == TURNED_IN:
        removal = delete(Progress.__table__).where(_key(role_id, mission_id), Progress.stage == TURNED_IN)
        change_one(database, removal, "Could not reopen the settled daily quest")
    change_one(database, row, "Could not open the daily quest attempt")
    return True


def settle_daily_attempt(database, role_id, mission_id, day):
    """Record payout for the current attempt, protecting it from a clock rollback.

    Args:
        database: Transaction advancing the quest and awarding its payout.
        role_id: Character completing the daily quest.
        mission_id: Opted-in quest being settled.
        day: Current world-day key.

    Returns:
        Whether the active attempt can pay on this day.

    Raises:
        IntegrityError: A payout receipt conflicts with stored history or could not be written.
    """
    previous = _last_daily_attempt(database, role_id, mission_id)
    if previous is None:
        row = insert(DailyAttempt).values(character_id=role_id, mission_id=mission_id, accepted_day=day, paid_day=day)
    elif previous.paid_day is not None or previous.accepted_day > day:
        return False
    else:
        row = (
            update(DailyAttempt)
            .where(
                DailyAttempt.character_id == role_id,
                DailyAttempt.mission_id == mission_id,
                DailyAttempt.accepted_day == previous.accepted_day,
                DailyAttempt.paid_day.is_(None),
            )
            .values(paid_day=day)
        )
    change_one(database, row, "Could not record the daily quest payout")
    return True


def discard_unpaid_daily_attempt(database, account_id, role_id, mission_id):
    """Discard unfinished daily progress while retaining every paid receipt."""
    current = _last_daily_attempt(database, role_id, mission_id)
    if current is None or current.paid_day is not None or not abandon(database, account_id, role_id, mission_id):
        return False
    statement = delete(DailyAttempt).where(
        DailyAttempt.character_id == role_id,
        DailyAttempt.mission_id == mission_id,
        DailyAttempt.accepted_day == current.accepted_day,
        DailyAttempt.paid_day.is_(None),
    )
    change_one(database, statement, "Could not discard the unfinished daily attempt")
    return True


def abandon(database, account_id, role_id, mission_id, *, before_entry=False):
    """Remove an unfinished objective without orphaning an in-flight journey.

    Args:
        database: Current write transaction.
        account_id: Account expected to own the role.
        role_id: Selected character.
        mission_id: Objective whose cancellation has been approved.
        before_entry: Require that no private arrival has been recorded.

    Returns:
        Whether the owned objective was removed.
    """
    owner = select(Character.id).where(Character.id == Progress.character_id, Character.account_id == account_id)
    statement = delete(Progress.__table__).where(
        _key(role_id, mission_id), Progress.stage.in_((ACCEPTED, COMPLETED)), owner.exists()
    )
    if before_entry:
        statement = statement.where(Progress.arrival_scene.is_(None))
    return execute(database, statement).rowcount == 1


def advance(database, role_id, mission_id, previous, stage):
    """Keep concurrent turn-ins from advancing the same mission twice."""
    change = update(Progress.__table__).where(_key(role_id, mission_id), Progress.stage == previous)
    return execute(database, change.values(stage=stage, copy_deadline=None)).rowcount == 1


def record_reward_item(database, role_id, mission_id, guid):
    """Record the exact bound item issued by a submitted profession reward.

    Args:
        database: Transaction containing the reward and submission.
        role_id: Character receiving the item.
        mission_id: Submitted awarding mission.
        guid: Newly issued item instance ID.
    """
    statement = update(Progress).where(_key(role_id, mission_id), Progress.stage == TURNED_IN)
    change_one(database, statement.values(reward_item_guid=guid), "Could not record issued mission item")


def complete_refinement(database, role_id, mission_id, guid, rank):
    """Complete an accepted refinement lesson and store the upgraded GUID.

    Args:
        database: Transaction containing a successful upgrade.
        role_id: Item owner.
        mission_id: Accepted refinement mission.
        guid: Actual upgraded item instance.
        rank: Newly saved refinement rank.

    Returns:
        Whether the required mission transition occurred.
    """
    statement = update(Progress).where(_active(role_id, mission_id))
    return (
        execute(
            database,
            statement.values(
                stage=COMPLETED,
                refined_item_guid=guid,
                verified_refinement_rank=rank,
                copy_deadline=None,
            ),
        ).rowcount
        == 1
    )


def extend_refinement(database, role_id, guid, previous_rank, rank):
    """Track consecutive upgrades from completion, even before the lesson is submitted.

    Args:
        database: Transaction containing the new item rank.
        role_id: Item owner.
        guid: Actual upgraded item instance.
        previous_rank: Rank before this operation.
        rank: Newly saved refinement rank.
    """
    matches = (
        Progress.character_id == role_id,
        Progress.stage.in_((COMPLETED, TURNED_IN)),
        Progress.refined_item_guid == guid,
        Progress.verified_refinement_rank == previous_rank,
    )
    expected = execute(database, select(func.count()).select_from(Progress).where(*matches)).fetchone()[0]
    statement = update(Progress).where(*matches).values(verified_refinement_rank=rank)
    if expected and execute(database, statement).rowcount != expected:
        raise IntegrityError("Could not record completed refinement prerequisite")


def issued_item(database, role_id, grant_id):
    """Return the identity of the item granted to this character.

    Args:
        database: Current mission transaction.
        role_id: Reward owner.
        grant_id: Mission that issued the weapon.

    Returns:
        The stored item GUID, or None without a submitted reward receipt.
    """
    return _read(database, Progress.reward_item_guid, _key(role_id, grant_id) & (Progress.stage == TURNED_IN))


def refinement_proof(database, role_id, grant_id, lesson_id):
    """Read the issued GUID and completed lesson's consecutive refinement evidence.

    Args:
        database: Current character transaction.
        role_id: Character being checked.
        grant_id: Server mission issuing the original weapon.
        lesson_id: Completed server refinement lesson.

    Returns:
        The matching issued GUID and earned rank, or None without complete proof.
    """
    guid = issued_item(database, role_id, grant_id)
    if guid is None:
        return None
    lesson = _key(role_id, lesson_id) & (Progress.stage == TURNED_IN) & (Progress.refined_item_guid == guid)
    rank = _read(database, Progress.verified_refinement_rank, lesson)
    return (guid, rank) if rank is not None else None


def selected_successor(database, role_id, mission_id):
    """Return the committed successor of a completed branch selection."""
    return _read(database, Progress.selected_successor, _key(role_id, mission_id))


def selected_choice_outcome(database, role_id, mission_id):
    """Read the committed option and its authored deltas, if recorded by this profile."""
    cols = Progress.selected_option, Progress.selected_deltas
    row = execute(database, select(*cols).where(_key(role_id, mission_id))).fetchone()
    return (row[0], tuple(json.loads(row[1]))) if row is not None and row[0] is not None else None


def choose_successor(database, role_id, mission_id, successor_id, *, option=None, deltas=()):
    """Record the first answer, its effect and turn-in in one conditional transition.

    Args:
        database: Transaction containing the accepted mission and all rewards.
        role_id: Character submitting the choice.
        mission_id: Mission being turned in.
        successor_id: Configured mission selected by the answer.
        option: Zero-based answer index, or None for a legacy caller.
        deltas: Authored choice effects already validated by the profile loader.

    Returns:
        Whether the active mission advanced with this choice.
    """
    statement = update(Progress.__table__).where(_active(role_id, mission_id), Progress.selected_successor.is_(None))
    values = {"stage": TURNED_IN, "selected_successor": successor_id}
    if option is not None:
        values.update(selected_option=option, selected_deltas=json.dumps(deltas, separators=(",", ":")))
    return execute(database, statement.values(**values)).rowcount == 1


def record_dialogue_visit(database, role_id, mission_id, visit_key):
    """Record a verified waypoint only while the dialogue mission is active.

    Args:
        database: Transaction containing the saved character movement.
        role_id: Character who reached the waypoint.
        mission_id: Active dialogue mission identifier.
        visit_key: Identity of the configured waypoint reached by the character.
    """
    statement = update(Progress.__table__).where(
        _active(role_id, mission_id),
        (Progress.dialogue_visit.is_(None)) | (Progress.dialogue_visit != visit_key),
    )
    execute(database, statement.values(dialogue_visit=visit_key))


def dialogue_visit_met(database, role_id, mission_id, visit_key):
    """Determine whether the active mission has visited its configured waypoint.

    Args:
        database: Transaction holding current mission progress.
        role_id: Character attempting the dialogue or its turn-in.
        mission_id: Mission requiring the waypoint.
        visit_key: Identity of the currently configured waypoint, or None.

    Returns:
        Whether no waypoint is required or its identity matches the saved visit.
    """
    return visit_key is None or _read(database, Progress.dialogue_visit, _key(role_id, mission_id)) == visit_key


def pickup_receipts(database, role_id, pickup_mission_id):
    """Collect the character's recorded pickup definitions for one local step.

    Args:
        database: Transaction containing current mission progress.
        role_id: Character who completed the interactions.
        pickup_mission_id: Identity of the local prerequisite step.

    Returns:
        Completed object IDs with the definitions verified at collection.
    """
    statement = select(PickupReceipt.object_id, PickupReceipt.definition).where(
        PickupReceipt.character_id == role_id, PickupReceipt.pickup_mission_id == pickup_mission_id
    )
    return dict(execute(database, statement).fetchall())


def record_pickup_receipt(database, role_id, pickup_mission_id, object_id, definition):
    """Save a newly verified distinct pickup without crediting its duplicate.

    Args:
        database: Transaction validating the collection.
        role_id: Character completing the interaction.
        pickup_mission_id: Identity of the local prerequisite step.
        object_id: Mounted object definition that was reached.
        definition: Current configured target and interaction identity.

    Returns:
        Whether a new receipt was saved for this object definition.
    """
    row = upsert(database, PickupReceipt).values(
        character_id=role_id, pickup_mission_id=pickup_mission_id, object_id=object_id, definition=definition
    )
    statement = row.on_conflict_do_update(
        index_elements=["character_id", "pickup_mission_id", "object_id"],
        set_={"definition": definition},
        where=PickupReceipt.definition != definition,
    )
    return execute(database, statement).rowcount == 1


def area_receipts(database, role_id, area_mission_id):
    """Read distinct area confirmations for a client's local quest step.

    Args:
        database: Transaction containing current mission evidence.
        role_id: Character whose evidence is checked.
        area_mission_id: Configured client prerequisite ID.

    Returns:
        Recorded target indices and their verified definitions.
    """
    statement = select(AreaReceipt.target_index, AreaReceipt.definition).where(
        AreaReceipt.character_id == role_id, AreaReceipt.area_mission_id == area_mission_id
    )
    return dict(execute(database, statement).fetchall())


def record_area_receipt(database, role_id, area_mission_id, target_index, definition):
    """Record one verified area without crediting its duplicate.

    Args:
        database: Transaction validating the character's interaction.
        role_id: Character that performed the local action.
        area_mission_id: Configured client prerequisite ID.
        target_index: Explicit area target slot.
        definition: Complete current prerequisite identity.

    Returns:
        Whether a new area receipt was saved for this definition.
    """
    row = upsert(database, AreaReceipt).values(
        character_id=role_id, area_mission_id=area_mission_id, target_index=target_index, definition=definition
    )
    statement = row.on_conflict_do_update(
        index_elements=["character_id", "area_mission_id", "target_index"],
        set_={"definition": definition},
        where=AreaReceipt.definition != definition,
    )
    return execute(database, statement).rowcount == 1


def record_item_operation(database, role_id, kind, operation_id):
    """Record the event once in the transaction containing its item mutation.

    Args:
        database: Transaction containing the validated operation and mission progress.
        role_id: Character that received or delivered the items.
        kind: Type of confirmed operation.
        operation_id: Server-issued identity stable across replay of that operation.

    Returns:
        True when this is the first record for the character and operation.

    Raises:
        IntegrityError: A new receipt could not be recorded.
    """
    receipt = upsert(database, ItemOperationReceipt).values(character_id=role_id, kind=kind, operation_id=operation_id)
    fields = ("character_id", "kind", "operation_id")
    if execute(database, receipt.on_conflict_do_nothing(index_elements=fields)).rowcount == 1:
        return True
    duplicate = select(ItemOperationReceipt.operation_id).where(
        ItemOperationReceipt.character_id == role_id,
        ItemOperationReceipt.kind == kind,
        ItemOperationReceipt.operation_id == operation_id,
    )
    if execute(database, duplicate).fetchone() is None:
        raise IntegrityError("Could not record the confirmed mission item operation")
    return False


def has_item_operation(database, role_id, kind, operation_id):
    """Read whether a confirmed operation was recorded for the given role.

    Args:
        database: Transaction containing current operation receipts.
        role_id: Character who performed the operation.
        kind: Item operation type.
        operation_id: Stable identity recorded when the operation committed.

    Returns:
        True if the requested receipt exists.
    """
    query = select(ItemOperationReceipt.operation_id).where(
        ItemOperationReceipt.character_id == role_id,
        ItemOperationReceipt.kind == kind,
        ItemOperationReceipt.operation_id == operation_id,
    )
    return execute(database, query).fetchone() is not None


def credit_objective(database, role_id, mission_id, award, total, *, expected_count=None):
    """Cap an active quest count and finish it exactly when the target is met.

    Args:
        database: Transaction containing the qualified game operation.
        role_id: Character receiving credit.
        mission_id: Active quest receiving credit.
        award: Positive amount earned by the operation.
        total: Configured amount required to complete the objective.
        expected_count: Required prior count when crediting an ordered stage.

    Returns:
        New count and stage, or None when the expected active stage no longer matches.
    """
    credited = Progress.loot_count + award
    statement = (
        update(Progress.__table__)
        .where(_active(role_id, mission_id))
        .values(
            loot_count=case((credited >= total, total), else_=credited),
            stage=case((credited >= total, COMPLETED), else_=Progress.stage),
        )
        .returning(Progress.loot_count, Progress.stage)
    )
    if expected_count is not None:
        statement = statement.where(Progress.loot_count == expected_count)
    return execute(database, statement).fetchone()


def credit_defeat(database, role_id, mission_id, award, total):
    """Apply one confirmed defeat using the existing objective counter."""
    return credit_objective(database, role_id, mission_id, award, total)


def mission_arrival(database, role_id, mission_id):
    """Read the recorded private arrival destination of a mission."""
    return _read(database, Progress.arrival_scene, _key(role_id, mission_id))


def record_arrival(database, role_id, mission_id, scene_class, origin, *, stage=ACCEPTED):
    """Record entry and its actual public source point before moving the role.

    Args:
        database: Transaction saving the admitted private instance.
        role_id: Character entering the arrival scene.
        mission_id: Accepted mission granting the entry.
        scene_class: Destination template class.
        origin: Current stored role from the admission check.
        stage: Verified accepted stage, or completed private report still awaiting submission.
    """
    source = json.dumps([origin["scene_class"], origin["scene_instance"], *(origin[axis] for axis in "xyz")])
    statement = (
        update(Progress.__table__)
        .where(_key(role_id, mission_id), Progress.stage == stage)
        .values(arrival_scene=scene_class, arrival_origin=source, arrival_acknowledged=None)
    )
    change_one(database, statement, "Could not record mission arrival")


def acknowledge_arrival(database, role_id, mission_id, scene_class):
    """Confirm a saved private entry without advancing its public return mission.

    Args:
        database: Transaction handling the private scene acknowledgement.
        role_id: Owner of the persisted private arrival.
        mission_id: Accepted mission granting entry.
        scene_class: Verified arrival scene template.
    """
    statement = update(Progress.__table__).where(_active(role_id, mission_id), Progress.arrival_scene == scene_class)
    execute(database, statement.values(arrival_acknowledged=True))


def complete_arrival_returns(database, role_id, scene_class, mission_ids):
    """Mark acknowledged journeys ready to claim in the native scene leave transaction.

    Args:
        database: Transaction saving the character's verified public return.
        role_id: Character leaving its own private scene.
        scene_class: Private instance's template.
        mission_ids: Authored return missions for this exact route.
    """
    statement = update(Progress.__table__).where(
        Progress.character_id == role_id,
        Progress.stage == ACCEPTED,
        Progress.mission_id.in_(mission_ids),
        Progress.arrival_scene == scene_class,
        Progress.arrival_acknowledged.is_(True),
    )
    execute(database, statement.values(stage=COMPLETED))


def arrival_origin(database, role_id, scene_class):
    """Resolve the unique retained source of an admitted private arrival.

    Args:
        database: Transaction reading the saved mission receipts.
        role_id: Character whose private arrival is missing.
        scene_class: Previously recorded arrival destination.

    Returns:
        The origin scene, instance and XYZ, or None for absent, legacy or conflicting receipts.
    """
    if "arrival_origin" not in table_columns(database, Progress.__tablename__):
        return None
    rows = execute(
        database,
        select(Progress.arrival_origin).where(
            Progress.character_id == role_id,
            Progress.arrival_scene == scene_class,
            Progress.stage.in_((ACCEPTED, COMPLETED, TURNED_IN)),
        ),
    )
    origins = {row[0] for row in rows}
    if len(origins) != 1 or None in origins:
        return None
    try:
        origin = json.loads(origins.pop())
    except (TypeError, ValueError):
        return None
    return tuple(origin) if isinstance(origin, list) and len(origin) == 5 else None


def clear_arrivals(database, role_id, scene_class, *, retain_selection=()):
    """Clear the role's receipts on exit, including when a mission profile was removed.

    Args:
        database: Current scene transaction, possibly without the optional mission table.
        role_id: Character leaving the instance.
        scene_class: Previous scene recorded for the character.
        retain_selection: Entrance mission IDs whose exclusive branch stays selected.
    """
    columns = table_columns(database, Progress.__tablename__)
    if "arrival_scene" not in columns:
        return
    values = {"arrival_scene": None}
    if "arrival_origin" in columns:
        values["arrival_origin"] = None
    if "arrival_acknowledged" in columns:
        values["arrival_acknowledged"] = None
    statement = update(Progress.__table__).where(
        Progress.character_id == role_id, Progress.arrival_scene == scene_class
    )
    if retain_selection:
        transient = {key: value for key, value in values.items() if key != "arrival_scene"}
        if transient:
            execute(database, statement.where(Progress.mission_id.in_(retain_selection)).values(**transient))
        statement = statement.where(Progress.mission_id.not_in(retain_selection))
    execute(database, statement.values(**values))


def _mission_timer_scope(role_id, mission_ids):
    """Select accepted countdown objectives for the requested role and profile.

    Args:
        role_id: Character whose countdowns are considered.
        mission_ids: Configured countdown objectives, or None to consider all.

    Returns:
        SQL condition shared by countdown reads and completions.
    """
    pending = (Progress.character_id == role_id) & (Progress.stage == ACCEPTED)
    return pending if mission_ids is None else pending & Progress.mission_id.in_(mission_ids)


def active_mission_timers(database, role_id, *, mission_ids=None):
    """Read the countdowns currently recorded for a character.

    Args:
        database: Transaction containing the character's mission snapshot.
        role_id: Character whose timers are requested.
        mission_ids: Configured countdown objectives, or None to read all of them.

    Returns:
        Mission IDs and saved deadlines ordered by mission ID.
    """
    remaining = select(Progress.mission_id, Progress.timer_deadline).where(
        _mission_timer_scope(role_id, mission_ids), Progress.timer_deadline.is_not(None)
    )
    return execute(database, remaining.order_by(Progress.mission_id)).fetchall()


def mission_timers(database, role_id, now, *, mission_ids=None):
    """Complete elapsed missions and reject a partial transition.

    Args:
        database: Current write transaction.
        role_id: Character whose timers are being reconciled.
        now: Current time in seconds.
        mission_ids: Currently configured countdown missions, or None to reconcile all.

    Returns:
        Completed mission IDs and remaining mission IDs with their deadlines.

    Raises:
        IntegrityError: A completed countdown could not be recorded.
    """
    due = update(Progress.__table__).where(_mission_timer_scope(role_id, mission_ids), Progress.timer_deadline <= now)
    statement = due.values(stage=COMPLETED, timer_deadline=None).returning(Progress.mission_id)
    completed = tuple(row[0] for row in execute(database, statement))
    active = active_mission_timers(database, role_id, mission_ids=mission_ids)
    if any(deadline <= now for _, deadline in active):
        raise IntegrityError("Timed mission completion left an elapsed deadline active")
    return completed, active


def access_stages(database, role_id, mission_ids):
    """Fetch only the stages referenced by the current admission check.

    Args:
        database: Transaction containing the character snapshot.
        role_id: Owner of the mission history.
        mission_ids: Positive and negative references in a validated access rule.

    Returns:
        Recorded stages by mission ID, excluding absent entries.
    """
    rows = select(Progress.mission_id, Progress.stage).where(
        Progress.character_id == role_id, Progress.mission_id.in_(mission_ids)
    )
    return {key: stage for key, stage in execute(database, rows)}


def snapshot(database, role_id):
    """Read ordered progress for the active mission list and completion flags."""
    rows = select(Progress.mission_id, Progress.stage, Progress.loot_count).where(Progress.character_id == role_id)
    return execute(database, rows.order_by(Progress.mission_id))


def start_mission_countdown(database, role_id, mission_id, deadline):
    """Start a waiting objective once, without restarting its active countdown.

    Args:
        database: Transaction containing the item use starting the objective.
        role_id: Character who used the item.
        mission_id: Active quest waiting for its initial timer.
        deadline: Completion time in world seconds.

    Returns:
        True if the previously unset deadline was recorded.
    """
    statement = update(Progress.__table__).where(_active(role_id, mission_id), Progress.timer_deadline.is_(None))
    return execute(database, statement.values(timer_deadline=deadline)).rowcount == 1


def current_copy_event(database, role_id, mission_id):
    """Get the active objective phase in a story or personal challenge."""
    return _read(database, Progress.copy_event, _active(role_id, mission_id))


def save_event(database, role_id, mission_id, phase):
    """Update the objective phase only while the mission is active."""
    statement = update(Progress.__table__).where(_active(role_id, mission_id)).values(copy_event=phase)
    change_one(database, statement, "Could not update the objective phase")


def copy_deadline(database, role_id, mission_id):
    """Read the attempt deadline without extending it."""
    return _read(database, Progress.copy_deadline, _key(role_id, mission_id))


def start_attempt(database, role_id, mission_id, deadline):
    """Keep an existing attempt deadline when the client re-enters."""
    statement = (
        update(Progress.__table__)
        .where(_active(role_id, mission_id))
        .values(copy_deadline=func.coalesce(Progress.copy_deadline, deadline))
        .returning(Progress.copy_deadline)
    )
    row = execute(database, statement).fetchone()
    if row is None:
        raise IntegrityError("Could not start the timed story attempt")
    return row[0]


def reset_attempt(database, role_id, mission_id):
    """Restart a timed objective without abandoning the underlying mission."""
    statement = update(Progress.__table__).where(_active(role_id, mission_id)).values(copy_event=0, copy_deadline=None)
    change_one(database, statement, "Could not reset the timed story attempt")


def reset_trial_attempt(database, role_id, mission_id):
    """Clear a failed timed movement challenge and its progress for the next run."""
    statement = update(Progress.__table__).where(_active(role_id, mission_id)).values(loot_count=0, copy_deadline=None)
    change_one(database, statement, "Could not restart the timed movement trial")


def begin_result(database, role_id, mission_id, deadline):
    """Announce a victory only once and keep its exit deadline across reconnects."""
    statement = update(Progress.__table__).where(_active(role_id, mission_id), Progress.copy_result_until.is_(None))
    return execute(database, statement.values(copy_result_until=deadline)).rowcount == 1


def result_until(database, role_id, mission_id):
    """Return the active victory deadline if the role is still in the copy."""
    return _read(database, Progress.copy_result_until, _active(role_id, mission_id))


def finish_result(database, role_id, mission_id):
    """Complete one active mission and clear its victory deadline."""
    statement = (
        update(Progress.__table__).where(_active(role_id, mission_id)).values(stage=COMPLETED, copy_result_until=None)
    )
    change_one(database, statement, "Could not finish the story copy result")
