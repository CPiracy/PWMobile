"""Exercise five daily exchange attempts by one persistent synthetic character."""

from datetime import timedelta

from quest_trade_replay import ACCOUNT, attach, pay_step, serve, snapshot, walk
from sqlalchemy import select, update
from test_quest_trade_replay import no_depart, trial_inputs

from pwm.db import mission_periods
from pwm.db.query import execute
from pwm.db.roles import Stats


def start_attempt(office, handler, variant, day):
    """Start the selected rotation and refuse another issue while it remains open.

    Args:
        office: Trade office attached to the persistent synthetic database.
        handler: Acknowledged handler for the same character.
        variant: Chain selected for the supplied UTC day.
        day: Expected start date of the attempt.

    Returns:
        Snapshot of the newly started chain with an empty current-day journal.
    """
    first = variant.steps[0]
    walk(office, handler, first.giver)
    merchant = office.merchants[first.giver.scene_id, first.giver.npc_id]
    assert office.begin(ACCOUNT, handler.role_id, first.mission_id, merchant)
    state = snapshot(office, handler.role_id)
    bag, _, _, period, journal = state
    assert period.start_day == day and period.next_mission_id == first.mission_id
    assert journal == {}
    assert len(bag) == 1 and next(iter(bag.values())).guid == period.token_guid
    assert not office.begin(ACCOUNT, handler.role_id, first.mission_id, merchant)
    assert snapshot(office, handler.role_id) == state
    return state


def complete_attempt(office, handler, variant, day, records, initial_rewards):
    """Finish the remaining steps and verify this day's exact receipt and reward.

    Args:
        office: Active trade office and the current clock.
        handler: Same character, positioned at the next giver.
        variant: Chain selected when the attempt was started.
        day: Start day of the attempt, even if it is now past midnight.
        records: Verified step reports already obtained before restart.
        initial_rewards: Silver and experience at the start of this attempt.

    Returns:
        Ordered verified reports for the entire completed rotation.
    """
    for step in variant.steps[len(records) :]:
        records.append(pay_step(office, handler, variant, step, frozenset(), no_depart, {}))
    bag, silver, experience, period, journal = snapshot(office, handler.role_id)
    assert not bag and period.start_day == day and period.next_mission_id is None and period.token_guid is None
    assert silver - initial_rewards[0] == variant.total_silver
    assert experience - initial_rewards[1] == variant.total_experience
    assert journal == {record["mission_id"]: record["token_guid"] for record in records}
    return records


def test_five_daily_rotations_keep_distinct_tokens_rewards_and_receipts(tmp_path):
    """Run four rotations then repeat the first with the same persisted character.

    Args:
        tmp_path: Isolated directory for the single synthetic SQLite world.
    """
    cycle, scenes = trial_inputs()
    epoch = cycle.policy.epoch_utc
    primary = cycle.variants[0].steps[0].giver.scene_id
    path = tmp_path / "five-days.sqlite3"
    all_records = []
    first = cycle.variants[0]
    with serve(path, cycle, scenes, primary, epoch) as office:
        role_id = office.game.create_role(ACCOUNT, "Courier", {2: 0, 3: 1}, [])["id"]
        with office.game.world.transaction(write=True) as db:
            assert (
                execute(
                    db, update(Stats).where(Stats.character_id == role_id).values(level=cycle.activity.minimum_level)
                ).rowcount
                == 1
            )
        with attach(office, role_id) as handler:
            started = start_attempt(office, handler, first, epoch)
            records = [pay_step(office, handler, first, first.steps[0], frozenset(), no_depart, {})]
            persisted = snapshot(office, role_id)
            endpoint = handler.position
    # The first day's unfinished chain must remain visible after changing the clock and restarting.
    next_day = epoch + timedelta(days=1)
    with serve(path, cycle, scenes, primary, next_day) as office:
        with attach(office, role_id) as handler:
            assert handler.position == endpoint
            assert snapshot(office, role_id) == persisted
            assert persisted[3].start_day == epoch and len(persisted[4]) == 1
            next_first = cycle.variants[1].steps[0]
            walk(office, handler, next_first.giver)
            merchant = office.merchants[next_first.giver.scene_id, next_first.giver.npc_id]
            assert not office.begin(ACCOUNT, role_id, next_first.mission_id, merchant)
            assert snapshot(office, role_id) == persisted
            walk(office, handler, first.steps[1].giver)
            all_records.append(complete_attempt(office, handler, first, epoch, records, (started[1], started[2])))
            # Day two can begin only after the open attempt from the previous day has been settled.
            started = start_attempt(office, handler, cycle.variants[1], next_day)
            all_records.append(
                complete_attempt(office, handler, cycle.variants[1], next_day, [], (started[1], started[2]))
            )
            closed = snapshot(office, role_id)
            assert not office.begin(ACCOUNT, role_id, next_first.mission_id, merchant)
            assert snapshot(office, role_id) == closed

    for index in range(2, 5):
        day = epoch + timedelta(days=index)
        variant = cycle.variants[index % 4]
        with serve(path, cycle, scenes, primary, day) as office:
            with attach(office, role_id) as handler:
                before = snapshot(office, role_id)
                assert before[3].start_day == day - timedelta(days=1)
                assert before[3].next_mission_id is None and len(before[4]) == 10
                started = start_attempt(office, handler, variant, day)
                if index == 4:
                    # At the active first mission of the repeated variant, reject its old token at the actual recipient.
                    step = variant.steps[0]
                    stale_token = all_records[0][0]["token_guid"]
                    walk(office, handler, step.recipient)
                    recipient = office.merchants[step.recipient.scene_id, step.recipient.npc_id]
                    assert started[3].token_guid != stale_token
                    assert not office.report(ACCOUNT, role_id, step.mission_id, recipient, stale_token)
                    assert snapshot(office, role_id) == started
                    walk(office, handler, step.giver)
                all_records.append(complete_attempt(office, handler, variant, day, [], (started[1], started[2])))
                done = snapshot(office, role_id)
                root = variant.steps[0]
                merchant = office.merchants[root.giver.scene_id, root.giver.npc_id]
                assert not office.begin(ACCOUNT, role_id, root.mission_id, merchant)
                assert snapshot(office, role_id) == done

    with serve(path, cycle, scenes, primary, epoch + timedelta(days=4)) as office:
        bag, silver, xp, period, journal = snapshot(office, role_id)
        assert not bag and period.root_mission_id == first.root_mission_id and period.next_mission_id is None
        assert silver == 5 * first.total_silver and xp == 5 * first.total_experience
        assert len(journal) == 10
        with office.game.world.transaction() as db:
            steps = mission_periods.CompletedStep
            rows = execute(
                db,
                select(steps.start_day, steps.mission_id, steps.token_guid).where(
                    steps.role_id == role_id,
                    steps.family_id == cycle.statistics_id,
                ),
            ).fetchall()
        expected = {
            ((epoch + timedelta(days=index)).isoformat(), entry["mission_id"], entry["token_guid"])
            for index, records in enumerate(all_records)
            for entry in records
        }
        assert {tuple(row) for row in rows} == expected
        assert len(rows) == len({row[2] for row in rows}) == 50
