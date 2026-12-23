"""Replay daily exchange variants against isolated transactional game worlds."""

from contextlib import contextmanager
from datetime import datetime, time, timedelta, timezone
from itertools import pairwise
from pathlib import Path
from unittest.mock import Mock

from acceptance_navigation import cache_route_searches, dry_step, route_to
from sqlalchemy import select, update

from pwm.api.local_world import LocalWorldServer
from pwm.db import mission_periods
from pwm.db.query import execute
from pwm.db.roles import Stats, owned_role
from pwm.db.wallet import wallet_balance
from pwm.game.global_game import GameHandler, GlobalGameServer
from pwm.game.global_inventory import BagItem, BagProfile, load_bag
from pwm.game.global_missions import MissionArea
from pwm.game.global_shop import SILVER_COIN
from pwm.game.mission_trade import TradeOffice

ACCOUNT = "trade-trial"
STARTING_STATS = {"1:0": {"max_hp": 100, "max_mp": 50, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}}


class TrialBlocked(RuntimeError):
    """The synthetic circuit cannot be continued using verified gameplay operations."""


def require(condition, reason):
    """Enforce a required condition of the synthetic trial.

    Args:
        condition: Result of the actual game or persistence check.
        reason: Diagnostic code to include in a blocked trial report.

    Raises:
        TrialBlocked: The required condition did not hold.
    """
    if not condition:
        raise TrialBlocked(reason)


@contextmanager
def serve(path, cycle, scenes, primary, day):
    """Open an isolated world with a fixed UTC date and only exchange tokens.

    Args:
        path: SQLite world file to create or reopen for this trial.
        cycle: Validated daily exchange cycle.
        scenes: Prepared public scenes indexed by numeric class.
        primary: Class of the initial scene for newly created characters.
        day: UTC calendar day supplied by the trial.

    Yields:
        TradeOffice bound to the active isolated world.

    Raises:
        ValueError: The supplied world or exchange profile is unusable.
    """
    items = {step.debit.item_id: BagItem(1, True) for step in cycle.variants[0].steps}
    clock = datetime.combine(day, time(), tzinfo=timezone.utc).timestamp()
    with LocalWorldServer(path, port=0, accounts={ACCOUNT: "x" * 32}) as world:
        world.clock = lambda: clock
        with GlobalGameServer(
            world,
            port=0,
            scene=scenes[primary],
            extra_scenes=tuple(scene for key, scene in scenes.items() if key != primary),
            send_mask=b"synthetic",
            bag=BagProfile(1, items),
            starting_stats=STARTING_STATS,
            mail=[],
        ) as game:
            yield TradeOffice(game, cycle)


@contextmanager
def attach(office, role_id):
    """Attach a synthetic acknowledged handler and capture scene assignments.

    Args:
        office: Trade office bound to the active trial world.
        role_id: ID of the persisted synthetic character.

    Yields:
        GameHandler registered in the world for authenticated operations.

    Raises:
        TrialBlocked: The saved public scene cannot be resolved.
    """
    game = office.game
    saved = game.role(ACCOUNT, role_id)
    handler = object.__new__(GameHandler)
    handler.server = game
    with game.world.transaction() as database:
        handler.scene = game.saved_public_scene(database, owned_role(database, ACCOUNT, role_id))
    require(handler.scene is not None, "saved_scene_unverified")
    handler.account, handler.role_id = game.world.accounts[ACCOUNT], role_id
    handler.request = object()
    handler.account.game_socket = handler.request
    handler.account.token = handler.token = "synthetic-trade"
    handler.account.deadline = float("inf")
    handler.position = tuple(saved[axis] for axis in "xyz")
    handler.scene_acknowledged = True
    handler.role_selection_pending = False
    handler.practice_aircraft = handler.airbus_ride = handler.copy_mount = handler.jump_attempt = None
    handler.pending_cast = handler.area_attempt = handler.pickup_attempt = handler.copy_victory = None
    handler.scene_player = None
    handler.reply = Mock()
    handler.publish_completed_mission = Mock()
    handler.publish_mission_turn_in = Mock()

    def enter(role, *, destination, entry_position=None):
        """Capture a committed scene assignment before simulated acknowledgment.

        Args:
            role: Stored character returned by the travel operation.
            destination: Assigned destination scene.
            entry_position: Exact committed arrival coordinates.

        Raises:
            TrialBlocked: The published scene or coordinates differ from the saved role.
        """
        require(role["scene_class"] == destination.class_id, "scene_assignment_mismatch")
        require(tuple(role[axis] for axis in "xyz") == tuple(entry_position), "entry_assignment_mismatch")
        handler.scene = destination
        handler.position = tuple(entry_position)
        handler.scene_acknowledged = False

    handler.enter_scene = Mock(side_effect=enter)
    game.connections.add(handler)
    try:
        yield handler
    finally:
        game.connections.remove(handler)


def snapshot(office, role_id):
    """Read the trial character's persisted exchange state together.

    Select the journal for the latest attempt's start day, including an
    unfinished attempt carried over across midnight.

    Args:
        office: Active trade office and its world.
        role_id: Synthetic character whose state is being checked.

    Returns:
        Tuple of bag contents, silver balance, experience, latest period state,
        and completed mission IDs mapped to their consumed token GUIDs.
    """
    game = office.game
    family = office.cycle.statistics_id
    with game.world.transaction() as database:
        role = owned_role(database, ACCOUNT, role_id)
        journal = mission_periods.CompletedStep
        state = mission_periods.latest(database, role_id, family)
        receipts = (
            execute(
                database,
                select(journal.mission_id, journal.token_guid).where(
                    journal.role_id == role_id,
                    journal.family_id == family,
                    journal.start_day == state.start_day.isoformat(),
                ),
            ).fetchall()
            if state is not None
            else []
        )
        return (
            load_bag(database, role_id),
            wallet_balance(database, role_id, SILVER_COIN, game.wallet_defaults[SILVER_COIN]),
            role["experience"],
            state,
            dict(receipts),
        )


def walk(office, handler, contact):
    """Persist a checked route from the current handler position to a merchant.

    Args:
        office: Trade office providing the actual position-saving operation.
        handler: Synthetic character handler in an acknowledged scene.
        contact: Required merchant position, scene, and interaction radius.

    Returns:
        Number of movement steps saved before reaching the contact.

    Raises:
        TrialBlocked: Movement, saved position, or contact verification fails.
    """
    scene = handler.scene
    require(handler.scene_acknowledged and scene.class_id == contact.scene_id, "unacknowledged_or_wrong_scene")
    area = MissionArea(tuple(contact.position), contact.radius)
    start = handler.position
    try:
        path = route_to(scene, start, area, dry_only=True)
    except (ValueError, AssertionError) as error:
        raise TrialBlocked(f"walk_unverified:{scene.class_id}:{contact.npc_id}") from error
    endpoint = path[-1] if path else start
    require(
        all(dry_step(scene, a, b) for a, b in pairwise((start, *path)))
        and scene.reaches_objective(endpoint, area, inclusive=False)
        and dry_step(scene, endpoint, area.position),
        f"dry_walk_unverified:{scene.class_id}:{contact.npc_id}",
    )
    for point in path:
        require(scene.accepts_move(handler.position, point), "movement_unverified")
        saved = office.game.save_position(
            ACCOUNT,
            handler.role_id,
            point,
            scene=scene,
            ground_profile=scene.ground_profile,
            mission_progress=handler.scene_acknowledged,
            move_from=handler.position,
        )
        require(saved is not None, "position_refused")
        handler.position = tuple(point)
    role = office.game.role(ACCOUNT, handler.role_id)
    require(
        role["scene_class"] == scene.class_id and tuple(role[axis] for axis in "xyz") == handler.position,
        "position_mismatch",
    )
    require(scene.reaches_objective(handler.position, area, inclusive=False), "contact_unreached")
    return len(path)


def pay_step(office, handler, variant, step, routes, depart, stops):
    """Walk, exchange the issued token, and verify that replay cannot pay again.

    Args:
        office: Trade office executing the exchange in the trial world.
        handler: Synthetic handler at the giver of the current step.
        variant: Ordered daily variant that owns the persisted attempt.
        step: Current token debit, recipient, replacement and expected rewards.
        routes: Explicitly permitted intercity scene pairs.
        depart: Authorized public transport callback for a checked transition.
        stops: Test-only arrival positions indexed by giver and recipient NPC IDs.

    Returns:
        Verified leg details, including saved endpoint, consumed token GUID,
        replacement token and committed experience and silver.

    Raises:
        TrialBlocked: Movement, arrival, receipt, reward, or replay verification fails.
    """
    role_id = handler.role_id
    before = snapshot(office, role_id)
    items, silver, experience, state, receipts = before
    require(
        state is not None
        and state.root_mission_id == variant.root_mission_id
        and state.next_mission_id == step.mission_id,
        "receipt_unverified",
    )
    require(len(items) == 1, "invalid_token_count")
    (token,) = items.values()
    require(
        token.guid == state.token_guid and token.item_id == step.debit.item_id and token.quantity == 1 and token.bound,
        "token_unverified",
    )
    giver, recipient = step.giver, step.recipient
    require(
        handler.scene.class_id == giver.scene_id
        and handler.scene.reaches_objective(handler.position, MissionArea(tuple(giver.position), giver.radius)),
        "giver_not_reached",
    )
    start = list(handler.position)
    stop = stops.get((giver.npc_id, recipient.npc_id))
    cross = giver.scene_id != recipient.scene_id
    if cross:
        require((giver.scene_id, recipient.scene_id) in routes, "transition_unverified")
    if cross or stop is not None:
        actor = office.merchants[giver.scene_id, giver.npc_id]
        count = handler.enter_scene.call_count
        kwargs = {"stops": stops} if stop is not None else {}
        require(
            depart(office, ACCOUNT, role_id, step.mission_id, actor, token.guid, routes, **kwargs), "departure_refused"
        )
        destination = office.game.scenes[recipient.scene_id]
        expected = tuple(stop if stop is not None else destination.spawn)
        saved = office.game.role(ACCOUNT, role_id)
        require(
            saved["scene_class"] == destination.class_id and tuple(saved[axis] for axis in "xyz") == expected,
            "arrival_position_mismatch",
        )
        require(
            handler.enter_scene.call_count == count + 1
            and handler.scene.class_id == destination.class_id
            and handler.position == expected
            and not handler.scene_acknowledged,
            "arrival_ack_missing",
        )
        handler.scene_acknowledged = True
        require(snapshot(office, role_id) == before, "departure_changed_payment")
    walk_start = list(handler.position)
    count = walk(office, handler, recipient)
    actor = office.merchants[recipient.scene_id, recipient.npc_id]
    require(office.report(ACCOUNT, role_id, step.mission_id, actor, token.guid), "report_refused")
    after = snapshot(office, role_id)
    bag, coins, xp, current, journal = after
    require(coins == silver + step.silver and xp == experience + step.experience, "incorrect_payment")
    require(
        current is not None
        and current.root_mission_id == variant.root_mission_id
        and current.start_day == state.start_day
        and current.next_mission_id == step.next_mission_id,
        "incorrect_receipt",
    )
    require(journal == receipts | {step.mission_id: token.guid}, "incorrect_completed_step")
    if step.grant is None:
        require(not bag and current.token_guid is None, "final_token_not_consumed")
    else:
        require(len(bag) == 1, "invalid_replacement_count")
        (replacement,) = bag.values()
        require(
            replacement.item_id == step.grant.item_id
            and replacement.quantity == 1
            and replacement.bound
            and replacement.guid == current.token_guid
            and replacement.guid != token.guid,
            "invalid_replacement_token",
        )
    require(not office.report(ACCOUNT, role_id, step.mission_id, actor, token.guid), "repeat_paid")
    require(snapshot(office, role_id) == after, "repeat_changed_state")
    return {
        "mission_id": step.mission_id,
        "start": start,
        "walk_start": walk_start,
        "endpoint": list(handler.position),
        "walk_steps": count,
        "departed": cross or stop is not None,
        "arrival_acknowledged": handler.scene_acknowledged if cross or stop is not None else None,
        "test_stop": list(stop) if stop is not None else None,
        "token_guid": token.guid,
        "next_token_guid": current.token_guid,
        "experience": step.experience,
        "silver": step.silver,
    }


def trial(cycle, variant, scenes, routes, path, day, depart, stops, open_world):
    """Run one rotation with a real database restart after its first exchange.

    Args:
        cycle: Validated daily exchange schedule.
        variant: One selected chain of the schedule.
        scenes: Prepared public scenes indexed by numeric class.
        routes: Explicitly permitted intercity scene pairs.
        path: Unused SQLite database path for the synthetic character.
        day: UTC start date selecting the variant.
        depart: Authorized travel callback.
        stops: Optional test arrival positions indexed by merchant pair.
        open_world: Context factory opening or restarting the selected server profile.

    Returns:
        JSON-compatible trial report with verified legs, committed progress,
        reward deltas, and any reason the circuit was blocked.
    """
    primary = variant.steps[0].giver.scene_id
    result = dict(
        root_mission_id=variant.root_mission_id,
        start_day=day.isoformat(),
        restart_day=(day + timedelta(days=1)).isoformat(),
        restarted=False,
        status="blocked",
        steps=[],
        steps_completed=0,
        completed_steps=[],
        experience=None,
        silver=None,
    )
    role_id = None
    before = None

    def summarize(office):
        """Record committed progress and deltas even when the circuit is blocked.

        Committed receipts can include a step that subsequently fails replay
        verification. The verified step list and trial status are independent.

        Args:
            office: Currently open trade office for this synthetic character.
        """
        if role_id is None or before is None:
            return
        _, coins, xp, state, receipts = snapshot(office, role_id)
        result.update(
            experience=xp - before[2],
            silver=coins - before[1],
            steps_completed=len(receipts),
            completed_steps=[s.mission_id for s in variant.steps if s.mission_id in receipts],
            next_mission_id=state.next_mission_id if state else None,
        )

    try:
        require(primary in scenes, "initial_scene_unconfigured")
        result["spawn"] = list(scenes[primary].spawn)
        with open_world(path, cycle, scenes, primary, day) as office:
            game = office.game
            created = game.create_role(ACCOUNT, "Courier", {2: 0, 3: 1}, [])
            role_id = created["id"]
            result.update(
                created_in=created["scene_class"],
                fixture_scene=primary,
                world_scenes=len(game.scenes),
                world_missions=len(game.missions),
            )
            with game.world.transaction(write=True) as database:
                if created["scene_class"] != primary:
                    game.save_copy_position(database, ACCOUNT, created, game.scenes[primary])
                require(
                    execute(
                        database,
                        update(Stats).where(Stats.character_id == role_id).values(level=cycle.activity.minimum_level),
                    ).rowcount
                    == 1,
                    "fixture_level_not_saved",
                )
            require(game.role(ACCOUNT, role_id)["level"] == cycle.activity.minimum_level, "fixture_level_mismatch")
            before = snapshot(office, role_id)
            result["fixture_role_id"] = role_id
            with attach(office, role_id) as handler:
                try:
                    require(handler.position == tuple(scenes[primary].spawn), "initial_spawn_mismatch")
                    first = variant.steps[0]
                    result["giver_walk_steps"] = walk(office, handler, first.giver)
                    result["giver_endpoint"] = list(handler.position)
                    actor = office.merchants[first.giver.scene_id, first.giver.npc_id]
                    require(office.begin(ACCOUNT, role_id, first.mission_id, actor), "begin_refused")
                    started = snapshot(office, role_id)
                    require(not office.begin(ACCOUNT, role_id, first.mission_id, actor), "repeat_begin_accepted")
                    require(snapshot(office, role_id) == started, "repeat_begin_changed_state")
                    result["steps"].append(pay_step(office, handler, variant, first, routes, depart, stops))
                    persisted = snapshot(office, role_id)
                    endpoint = handler.scene.class_id, handler.position
                finally:
                    summarize(office)
        with open_world(path, cycle, scenes, primary, day + timedelta(days=1)) as office:
            require(
                (len(office.game.scenes), len(office.game.missions))
                == (result["world_scenes"], result["world_missions"]),
                "restart_profile_mismatch",
            )
            with attach(office, role_id) as handler:
                try:
                    require(snapshot(office, role_id) == persisted, "restart_state_mismatch")
                    require((handler.scene.class_id, handler.position) == endpoint, "restart_position_mismatch")
                    result["restarted"] = True
                    for step in variant.steps[1:]:
                        result["steps"].append(pay_step(office, handler, variant, step, routes, depart, stops))
                    bag, coins, xp, state, journal = snapshot(office, role_id)
                    require(
                        not bag
                        and state.next_mission_id is None
                        and state.token_guid is None
                        and len(journal) == len(variant.steps),
                        "incomplete_circuit",
                    )
                    require(
                        coins - before[1] == variant.total_silver and xp - before[2] == variant.total_experience,
                        "incorrect_total_payment",
                    )
                    saved = snapshot(office, role_id)
                    next_clock = office.game.world.clock
                    office.game.world.clock = lambda: datetime.combine(day, time(), tzinfo=timezone.utc).timestamp()
                    try:
                        first = variant.steps[0]
                        actor = office.merchants[first.giver.scene_id, first.giver.npc_id]
                        require(not office.begin(ACCOUNT, role_id, first.mission_id, actor), "daily_repeat_accepted")
                        require(snapshot(office, role_id) == saved, "daily_repeat_changed_state")
                    finally:
                        office.game.world.clock = next_clock
                    result["daily_repeat_refused"] = True
                    result["status"] = "completed"
                finally:
                    summarize(office)
    except (TrialBlocked, ValueError) as error:
        result["status"] = "blocked"
        result["reason"] = str(error)
    return result


def run_trade_trials(cycle, scenes, routes, directory, *, depart, stops=None, open_world=serve):
    """Replay every UTC rotation on independent databases using actual game operations.

    Args:
        cycle: Validated TradeCycle with four ordered variants.
        scenes: Prepared public Scene instances indexed by class ID.
        routes: Verified intercity scene pairs.
        directory: Output directory for isolated synthetic SQLite worlds.
        depart: Authorized public transport callback.
        stops: Optional authored test stops indexed by giver and recipient NPC IDs.
        open_world: Context factory for an isolated world with synthetic or mounted settings.

    Returns:
        JSON-compatible per-rotation results and committed reward and step totals.

    Raises:
        FileExistsError: A trial database path is already occupied.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    paths = [directory / f"trade-{variant.root_mission_id}.sqlite3" for variant in cycle.variants]
    if any(path.exists() for path in paths):
        raise FileExistsError("Trade replay requires unused synthetic database paths")
    with cache_route_searches():
        results = [
            trial(
                cycle,
                variant,
                scenes,
                routes,
                path,
                cycle.policy.epoch_utc + timedelta(days=index),
                depart,
                stops or {},
                open_world,
            )
            for index, (variant, path) in enumerate(zip(cycle.variants, paths, strict=True))
        ]
    return {
        "scope": "synthetic_trade_runtime_replay",
        "fixture_level": cycle.activity.minimum_level,
        "variants": results,
        "completed_roots": [row["root_mission_id"] for row in results if row["status"] == "completed"],
        "blocked_roots": [row["root_mission_id"] for row in results if row["status"] == "blocked"],
        "summary": {
            "rotations": len(results),
            "persisted_steps": sum(row["steps_completed"] for row in results),
            "verified_steps": sum(len(row["steps"]) for row in results),
        },
    }
