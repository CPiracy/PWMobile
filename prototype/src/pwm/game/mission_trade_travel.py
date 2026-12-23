"""Move an active exchange courier to a checked, authored public stop."""

from collections.abc import Mapping

from pwm.db import errors as storage_errors
from pwm.db import mission_periods
from pwm.db.roles import owned_role
from pwm.game.global_inventory import load_bag
from pwm.game.global_missions import MissionArea
from pwm.game.mission_trade import TradeOffice
from pwm.game.navigation import wire_height


def _public_scene(game, scene):
    """Check that the map permits ordinary entry without a separate admission.

    Args:
        game: Registered world and its admission maps.
        scene: Registered scene or None if absent.

    Returns:
        Whether a local travel service may use the map.
    """
    return (
        scene is not None
        and scene.supports_public_return
        and scene.require_ground_contact
        and not scene.arrival_only
        and not scene.phoenix_readiness
        and scene.class_id not in game.restricted_recovery_maps
        and (game.wedding_route is None or scene is not game.wedding_route[1])
    )


def safe_stop(scene, point, contacts):
    """Validate a dry arrival outside the relevant merchant contact areas.

    Args:
        scene: Destination map with checked ground.
        point: Authored stop or normal city spawn.
        contacts: Source and destination contacts in this destination map.

    Returns:
        Whether both persisted and float32 assignment positions are valid.
    """
    if not scene.accepts_entry_position(point, scene.ground_profile):
        return False
    assigned = tuple(wire_height(value) for value in point)
    areas = [MissionArea(tuple(contact.position), contact.radius) for contact in contacts]
    return all(
        scene.ground.on_surface(position)
        and not scene.ground.in_water(position)
        and not any(area.contains(position) for area in areas)
        for position in (point, assigned)
    )


def depart(
    office: TradeOffice,
    account_id: str,
    role_id: int,
    mission_id: int,
    actor_id: int,
    token_guid: int,
    routes: frozenset[tuple[int, int]],
    *,
    stops: Mapping[tuple[int, int], tuple[float, float, float]] | None = None,
) -> bool:
    """Save an admitted courier's trip without paying or advancing the exchange.

    The live account lock keeps other handler actions out of the transaction.
    The active receipt, exact bound token and persisted source position must
    agree when saving the normal public destination. Scene publication happens
    after the position commits and a disconnected role can restore that entry.

    Args:
        office: Validated trade cycle and its public merchants.
        account_id: Expected character owner.
        role_id: Selected character taking the trip.
        mission_id: Current step of an existing attempt.
        actor_id: Exact giver at the departure point.
        token_guid: Issued bound inventory instance for the current step.
        routes: Explicit allowed directed intercity scene pairs.
        stops: Optional authored destination points by directional merchant NPC pair.

    Returns:
        True if the destination was committed, or False on refused travel.
    """
    step = office.steps.get(mission_id) if type(mission_id) is int else None
    if (
        step is None
        or type(account_id) is not str
        or not account_id
        or type(role_id) is not int
        or role_id <= 0
        or type(token_guid) is not int
        or token_guid <= 0
        or type(routes) is not frozenset
        or (stops is not None and not isinstance(stops, Mapping))
    ):
        return False
    giver, recipient = step.giver, step.recipient
    scene_pair = (giver.scene_id, recipient.scene_id)
    merchant_pair = (giver.npc_id, recipient.npc_id)
    same_map = giver.scene_id == recipient.scene_id
    explicit = stops is not None and merchant_pair in stops
    if (same_map and not explicit) or (not same_map and scene_pair not in routes):
        return False

    game = office.game
    account = game.world.account_for_session(account_id)
    source = game.scenes.get(giver.scene_id)
    destination = game.scenes.get(recipient.scene_id)
    if account is None or not _public_scene(game, source) or not _public_scene(game, destination):
        return False
    with account.lock:
        handler = game.active_handler(account, role_id)
        if (
            handler is None
            or handler.role_selection_pending
            or any(
                action is not None
                for action in (
                    handler.practice_aircraft,
                    handler.airbus_ride,
                    handler.copy_mount,
                    handler.jump_attempt,
                    handler.pending_cast,
                    handler.area_attempt,
                    handler.pickup_attempt,
                    handler.copy_victory,
                )
            )
        ):
            return False
        with game.connections_lock:
            if game.duels.active(handler.scene_player, game.world.clock()) is not None:
                return False
        try:
            with game.world.transaction(write=True) as database:
                role = owned_role(database, account_id, role_id)
                if not office._at_contact(database, role, giver, actor_id):
                    return False
                line = game.saved_public_scene(database, role)
                if (
                    line is not handler.scene
                    or tuple(role[axis] for axis in "xyz") != handler.position
                    or not game.permits_room_action(database, role, line)
                ):
                    return False
                if same_map:
                    destination = line
                point = stops[merchant_pair] if explicit else destination.spawn
                if not safe_stop(destination, point, (giver, recipient) if same_map else (recipient,)):
                    return False
                current = mission_periods.latest(database, role_id, office.cycle.statistics_id)
                if current is None or (current.next_mission_id, current.token_guid) != (mission_id, token_guid):
                    return False
                if not any(
                    item.guid == token_guid and item.bound and item.quantity == 1 and item.item_id == step.debit.item_id
                    for item in load_bag(database, role_id).values()
                ):
                    return False
                saved = game.save_copy_position(database, account_id, role, destination, position=tuple(point))
        except storage_errors.Error:
            return False
        try:
            handler.enter_scene(saved, destination=destination, entry_position=tuple(point))
        except (storage_errors.Error, OSError):
            handler.scene_acknowledged = False
        return True
