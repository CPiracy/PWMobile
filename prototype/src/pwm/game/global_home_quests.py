"""Match committed Homestead actions to active missions."""

from dataclasses import dataclass, field

from pwm.db import homestead as homes
from pwm.db import missions as store
from pwm.db.errors import IntegrityError
from pwm.game import local_campaign
from pwm.game.global_inventory import consume_item_stack, load_bag, spend_material
from pwm.game.global_world_time import world_day
from pwm.game.local_rules import RuleError
from pwm.protocol.catalog import command_type, single_values

LEAVE_HOME = 10832
UNLOCK_ZONE = 11049
ZONE_UNLOCKED = 11716
PRODUCTION = 11532
PRODUCTION_STATE = 10814
START_PRODUCTION = 0
COLLECT_PRODUCTION = 1
TAKE_HARVEST = 7
CONSTRUCTION = 10984
CONSTRUCTION_RESULT = 12966
STUDY_GEOMANCY = 13011
FORTUNE_EQUIPMENT = 10259
TELL_FORTUNE = 10594
FORTUNE_RESULT = 10551
PRAY = 10701
PRAYER_RESULT = 11176
DONATE = 12306
COMMANDS = frozenset((UNLOCK_ZONE, PRODUCTION, CONSTRUCTION, STUDY_GEOMANCY, TELL_FORTUNE, PRAY, DONATE))
STATE_KEY = "homestead_work"
ZERO_BALANCE = (0, 0, 0)
REDWOOD_COSTS = (33, 16, 16)


@dataclass(frozen=True)
class WorkResult:
    """Describe a committed home operation and its wire acknowledgement."""

    operation: str
    target: int | None = None
    response: tuple | None = None
    bag_slots: dict = field(default_factory=dict)


@dataclass(frozen=True)
class HomeTransaction:
    """Hold both authorized layouts in the same world write transaction."""

    database: object
    profile: object
    starting: tuple
    owner: int
    actor: int
    home_guid: int
    home: object
    visitor: object
    now: int

    @property
    def state(self):
        """Return the owner's mutable work record."""
        return self.home.data.setdefault(STATE_KEY, {})

    @property
    def self_home(self):
        """Identify commands from the layout owner."""
        return self.owner == self.actor


def resources(layout, starting):
    """Combine the profile and Workshop balance with completed production."""
    delta = layout.data.get(STATE_KEY, {}).get("resources", ZERO_BALANCE)
    stools = layout.data.get("home_workshop_stools", 0)
    return tuple(
        max(0, base + bonus - stools * cost) for base, bonus, cost in zip(starting, delta, REDWOOD_COSTS, strict=True)
    )


def _deposit(tx, layout, resource, amount):
    """Transfer one positive quantity to the correct homestead resource."""
    if resources(layout, tx.starting)[resource] + amount > tx.profile.resource_limit:
        return False
    state = layout.data.setdefault(STATE_KEY, {})
    stock = state.setdefault("resources", [0, 0, 0])
    stock[resource] += amount
    return True


def _spend(tx, material):
    """Spend the validated item's quantity from the owner's actual backpack."""
    return spend_material(tx.database, tx.owner, material.item_id, material.quantity)


def _unlock(tx, values):
    """Consume one permit and open a previously locked native zone."""
    if values.keys() != {1, 2} or not tx.self_home or values[1] != tx.home_guid:
        return None
    zone = values[2]
    zones = tx.state.setdefault("zones", [])
    if (
        zone in zones
        or not any(rule.zone == zone for rule in tx.profile.production)
        or any(rule.zone < zone and rule.zone not in zones for rule in tx.profile.production)
    ):
        return None
    slots = _spend(tx, tx.profile.unlock_material)
    if slots is None:
        return None
    zones.append(zone)
    return WorkResult("unlock", zone, (ZONE_UNLOCKED, command_type(ZONE_UNLOCKED)(f1=True, f2=zone)), slots)


def _produce(tx, values):
    """Start, harvest or take a share from a checked production facility."""
    if values.keys() not in ({1, 2, 3, 4}, {1, 2, 3, 4, 5}) or values[1] != tx.home_guid or values[2] != tx.owner:
        return None
    rule = next((entry for entry in tx.profile.production if entry.guid == values[3]), None)
    if rule is None or rule.zone not in tx.state.get("zones", ()):
        return None
    action, parameter = values[4], values.get(5, 0)
    jobs = tx.state.setdefault("production", {})
    slot = str(rule.guid)
    job = jobs.get(slot)
    expired = job is not None and tx.now >= job["ready"] + rule.expires_after
    slots = {}
    if action == START_PRODUCTION and tx.self_home and parameter == rule.seed and (job is None or expired):
        slots = spend_material(tx.database, tx.owner, rule.seed, 1)
        if slots is None:
            return None
        jobs[slot] = {"start": tx.now, "ready": tx.now + rule.duration, "taken": False}
        operation, amount = "produce", rule.seed
    elif job is None or expired or tx.now < job["ready"] or parameter != 0:
        return None
    elif action == COLLECT_PRODUCTION and tx.self_home:
        amount = rule.output - (rule.guest_output if job["taken"] else 0)
        if not _deposit(tx, tx.home, rule.resource, amount):
            return None
        del jobs[slot]
        operation = "collect"
    elif action == TAKE_HARVEST and not tx.self_home and not job["taken"]:
        if homes.personal_home(tx.database, tx.actor) is None:
            return None
        amount = rule.guest_output
        if not _deposit(tx, tx.visitor, rule.resource, amount):
            return None
        job["taken"] = True
        operation = "take"
    else:
        return None
    message = command_type(PRODUCTION_STATE)(
        f1=tx.home_guid, f2=tx.owner, f3=rule.guid, f4=action, f5=amount, f6=tx.now
    )
    return WorkResult(operation, rule.zone, (PRODUCTION_STATE, message), slots)


def _construct(tx, values):
    """Check stock and consume the material before replacing a home function."""
    if values.keys() != {1, 2} or not tx.self_home or values[1] != tx.home_guid:
        return None
    rule = next((entry for entry in tx.profile.construction if entry.previous_guid == values[2]), None)
    completed = tx.state.setdefault("construction", [])
    if (
        rule is None
        or rule.previous_guid in completed
        or any(
            balance < need
            for balance, need in zip(resources(tx.home, tx.starting), rule.required_resources, strict=True)
        )
        or not rule.raises_home_level
        and any(build.raises_home_level and build.previous_guid not in completed for build in tx.profile.construction)
    ):
        return None
    slots = _spend(tx, rule.material)
    if slots is None:
        return None
    completed.append(rule.previous_guid)
    if rule.raises_home_level:
        tx.state["level"] = 2
    payload = command_type(CONSTRUCTION_RESULT)(f1=0, f2=tx.home_guid, f3=rule.previous_guid, f4=rule.next_guid)
    return WorkResult("upgrade", rule.previous_id, (CONSTRUCTION_RESULT, payload), slots)


def _donate(tx, values):
    """Donate a supported furniture item by its exact backpack GUID."""
    if values.keys() != {1, 2} or not 1 <= values[2] <= 99:
        return None
    selected = next(
        (
            (index, item)
            for index, item in load_bag(tx.database, tx.owner).items()
            if item.guid == values[1] and item.item_id == tx.profile.donated_item
        ),
        None,
    )
    if selected is None or selected[1].quantity < values[2]:
        return None
    contribution = tx.state.get("contribution", 0) + values[2] * tx.profile.donation_contribution
    if contribution >= 2**31:
        return None
    slots = consume_item_stack(tx.database, tx.owner, *selected, values[2])
    tx.state["contribution"] = contribution
    return WorkResult("donate", bag_slots=slots)


def atmosphere_balance(state, profile, now):
    """Restore the usable atmosphere and keep fractional recovery intervals."""
    at = state.get("atmosphere_at", now)
    ticks = max(0, now - at) // profile.atmosphere_interval
    balance = min(
        profile.atmosphere_limit, state.get("atmosphere", profile.initial_atmosphere) + ticks * profile.atmosphere_gain
    )
    return balance, at + ticks * profile.atmosphere_interval


def _ritual(tx, command, values):
    """Perform one paid study, divination or prayer per game day."""
    profile = tx.profile
    day = world_day(tx.now)
    atmosphere, at = atmosphere_balance(tx.state, profile, tx.now)
    if command == STUDY_GEOMANCY and values == {1: 1}:
        operation, cost = "study", profile.study_cost
        result = profile.study_item
        position = len(tx.state.get("studies", ()))
        if position >= 99:
            return None
        packet = (
            FORTUNE_EQUIPMENT,
            command_type(FORTUNE_EQUIPMENT)(f1=[position], f2=[0], f3=[result], f4=[1], f5=[0], f6=[1]),
        )
    elif command == TELL_FORTUNE and not values:
        operation, cost = "fortune", profile.fortune_cost
        result = profile.fortune_results[(day + tx.owner) % len(profile.fortune_results)]
        packet = (FORTUNE_RESULT, command_type(FORTUNE_RESULT)(f1=result))
    elif command == PRAY and values == {1: tx.home_guid}:
        operation, cost = "prayer", profile.prayer_cost
        result = tx.now + profile.prayer_seconds
        packet = prayer_message(profile, result)
    else:
        return None
    if atmosphere < cost or tx.state.get(operation, (None,))[0] == day:
        return None
    tx.state["atmosphere"] = atmosphere - cost
    tx.state["atmosphere_at"] = at
    tx.state[operation] = [day, result]
    if operation == "study":
        tx.state.setdefault("studies", []).append(result)
    return WorkResult("pray" if operation == "prayer" else operation, response=packet)


def snapshot(message, layout, profile, now):
    """Add durable zones, facilities, balances and any working jobs to HomeData."""
    state = layout.data.get(STATE_KEY, {})
    zones = state.get("zones", ())
    message.f16.add(f1=1, f2=True)
    message.f46 = True
    message.f44 = True
    message.f66 = True
    message.f15 = state.get("contribution", 0)
    message.f25 = message.f26 = message.f27 = profile.resource_limit
    message.f43 = atmosphere_balance(state, profile, now)[0]
    completed = set(state.get("construction", ()))
    for rule in profile.construction:
        if rule.previous_guid in completed:
            message.f64.add(f1=rule.next_guid, f2=rule.next_id)
        else:
            message.f64.add(f1=rule.previous_guid, f2=rule.previous_id)
    jobs = state.get("production", {})
    for rule in profile.production:
        opened = rule.zone in zones
        message.f16.add(f1=rule.zone, f2=opened)
        if not opened:
            continue
        message.f64.add(f1=rule.guid, f2=rule.facility_id)
        job = jobs.get(str(rule.guid))
        if job is not None and now < job["ready"] + rule.expires_after:
            message.f35.add(f1=rule.guid, f2=rule.resource + 4, f3=rule.seed, f4=job["start"], f14=int(job["taken"]))


def active_rituals(layout, profile, now):
    """Restore active prayer and all generated equipment for the owner."""
    state = layout.data.get(STATE_KEY, {})
    if (prayer := state.get("prayer")) is not None and prayer[1] > now:
        yield prayer_message(profile, prayer[1])
    if studies := state.get("studies"):
        count = len(studies)
        yield (
            FORTUNE_EQUIPMENT,
            command_type(FORTUNE_EQUIPMENT)(
                f1=list(range(count)), f2=[0] * count, f3=studies, f4=[1] * count, f5=[0] * count, f6=[1] * count
            ),
        )


def prayer_message(profile, expires):
    """Encode the saved prayer start and attribute for this client."""
    return (
        PRAYER_RESULT,
        command_type(PRAYER_RESULT)(
            f1=[profile.prayer_attribute], f2=[profile.prayer_value], f5=expires - profile.prayer_seconds, f6=1
        ),
    )


def apply(database, profile, starting, owner, actor, command, payload, now, *, decoded=None):
    """Commit a valid request against the actual owner, plot and backpack.

    The caller owns the transaction, including any associated quest credit.
    """
    values = single_values(command, payload, decoded=decoded)
    guid = homes.personal_home(database, owner)
    if values is None or guid is None or not 0 <= now < 2**31 or owner != actor and command != PRODUCTION:
        return None
    layout = local_campaign.load(database, owner, now)
    try:
        layout.require_plot_access(owner, actor)
    except RuleError:
        return None
    visitor = layout if owner == actor else local_campaign.load(database, actor, now)
    tx = HomeTransaction(database, profile, starting, owner, actor, guid, layout, visitor, now)
    if command == UNLOCK_ZONE:
        result = _unlock(tx, values)
    elif command == PRODUCTION:
        result = _produce(tx, values)
    elif command == CONSTRUCTION:
        result = _construct(tx, values)
    elif command == DONATE:
        result = _donate(tx, values)
    else:
        result = _ritual(tx, command, values)
    if result is None:
        return None
    if result.operation == "collect":
        balance, at = atmosphere_balance(tx.state, profile, now)
        tx.state["atmosphere"] = min(profile.atmosphere_limit, balance + result.response[1].f5)
        tx.state["atmosphere_at"] = at
    local_campaign.save(database, owner, layout)
    if actor != owner:
        local_campaign.save(database, actor, visitor)
    return result


def credit(database, quests, role_id, operation, *, target=None, home_guid=None):
    """Update accepted objectives with an action from the authorized home transaction.

    A guest entry is counted once per home and per accepted daily attempt.
    The caller advances a real home operation before calling this function.
    """
    updates = []
    for quest in quests.get(operation, ()):
        rule = quest.home_objective
        key = quest.mission_id
        if (
            rule.target is not None
            and target != rule.target
            or store.mission_stage(database, role_id, key) != store.ACCEPTED
        ):
            continue
        if operation == "visit_guest":
            attempt = store.current_daily_attempt(database, role_id, key) if quest.repeat_daily else 0
            if home_guid is None or attempt is None:
                continue
            if not store.record_item_operation(database, role_id, "hvisit", f"{key}:{attempt}:{home_guid}"):
                continue
        result = store.credit_objective(database, role_id, key, 1, rule.count)
        if result is None:
            raise IntegrityError(f"Could not credit homestead objective for mission {key}")
        count, stage = result
        updates.append((key, count, stage == store.COMPLETED))
    return updates
