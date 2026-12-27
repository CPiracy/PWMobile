"""Execute daily exchanges against a saved role, a grounded NPC and a specific bound item."""

from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from pwm.config.mission_trade_cycle import TradeCycle, entry_offer
from pwm.db import mission_periods, missions
from pwm.db.roles import owned_role
from pwm.db.wallet import save_wallet_balance, wallet_balance
from pwm.game import global_growth_missions
from pwm.game.global_inventory import Stack, add_items, consume_item_stack, load_bag
from pwm.game.global_missions import MAX_EXPERIENCE, MissionArea
from pwm.game.global_shop import MAX_BALANCE, SILVER_COIN
from pwm.game.global_world_time import calendar, world_day

EPOCH_DATE = date(1970, 1, 1)


@dataclass(frozen=True)
class TradeReceipt:
    """Committed character and inventory changes to publish to the owner."""

    role: dict
    bag_slots: dict[int, Stack | None]
    silver_balance: int | None = None
    advanced: bool = False
    mission_updates: tuple[tuple[int, int, bool], ...] = ()


class TradeOffice:
    """Apply a validated daily circuit without accepting offline review documents."""

    def __init__(self, game, cycle, *, startup_database=None):
        """Check token isolation and bind the actual public merchants for the whole family.

        Args:
            game: World providing the clock, maps, inventory and progression.
            cycle: Validated exchange schedule with explicit local prices.
            startup_database: Existing write transaction during ordinary startup.

        Raises:
            ValueError: A contact, item or payout is unusable, or the save still
                contains a payable ordinary mission in this family.
        """
        if type(cycle) is not TradeCycle or game.bag is None or SILVER_COIN not in game.wallet_defaults:
            raise ValueError("An exchange cycle requires an explicit schedule, backpack and silver wallet")
        self.game = game
        self.cycle = cycle
        self.steps = {}
        self.merchants = {}
        for variant in cycle.variants:
            for step in variant.steps:
                if step.mission_id in game.missions:
                    raise ValueError("An exchange must not share a payable ordinary mission")
                self.steps[step.mission_id] = step
        for step in cycle.variants[0].steps:
            token = game.bag.items.get(step.debit.item_id)
            if token is None or token.max_stack != 1 or not token.bound:
                raise ValueError("Each daily token needs a distinct bound inventory slot")
            contact = step.giver
            scene = game.scenes.get(contact.scene_id)
            key = (contact.scene_id, contact.npc_id)
            actors = [actor for actor in scene.npcs if actor.data_id == contact.npc_id] if scene else []
            if (
                len(actors) != 1
                or not scene.supports_public_return
                or not scene.require_ground_contact
                or actors[0].position != tuple(contact.position)
                or actors[0].force != 1
                or actors[0].recovery_silver is not None
                or key in game.relocated_contacts
                or (scene.class_id, actors[0].server_id) in game.combat_targets
                or not scene.accepts_entry_position(actors[0].position, scene.ground_profile)
                or scene.ground.in_water(actors[0].position)
            ):
                raise ValueError(f"Unverified public merchant for exchange {step.mission_id}")
            self.merchants[key] = actors[0].server_id
        startup = game.world.transaction(write=True) if startup_database is None else nullcontext(startup_database)
        with startup as database:
            if (unfinished := missions.first_unfinished_mission(database, tuple(self.steps))) is not None:
                raise ValueError(
                    f"Finish unfinished ordinary mission {unfinished} on the previous profile before switching"
                )
            mission_periods.initialize(database)

    def _calendar_time(self):
        """Read the world clock once and select the configured calendar date.

        Returns:
            The UTC timestamp and the date used for this rotation's attempt key.
        """
        timestamp = self.game.world.clock()
        now = datetime.fromtimestamp(timestamp, timezone.utc)
        if self.cycle.policy.calendar == "world_day":
            with calendar(self.game.world.settings.game):
                return now, EPOCH_DATE + timedelta(days=world_day(timestamp))
        return now, now.date()

    def _at_contact(self, database, role, contact, actor_id, *, expected_scene=None):
        """Check the persisted position against the configured NPC, line and walkable area.

        Args:
            database: Transaction including the role and any public line assignment.
            role: Stored character or None for a mismatched account.
            contact: Selected giver or recipient.
            actor_id: Requested actor instance.
            expected_scene: Acknowledged live scene for a request from the game connection.

        Returns:
            Whether the owner can reach this merchant without crossing invalid terrain.
        """
        if (
            not role
            or role["hp"] is None
            or role["hp"] <= 0
            or type(actor_id) is not int
            or role["scene_class"] != contact.scene_id
            or self.merchants[contact.scene_id, contact.npc_id] != actor_id
        ):
            return False
        scene = self.game.saved_public_scene(database, role)
        position = tuple(role[name] for name in "xyz")
        area = MissionArea(tuple(contact.position), contact.radius)
        return (
            scene is not None
            and (
                expected_scene is None
                or (scene.class_id, scene.instance) == (expected_scene.class_id, expected_scene.instance)
            )
            and scene.accepts_saved_position(position, role["ground_profile"])
            and scene.reaches_objective(position, area)
        )

    def begin(self, account_id, role_id, mission_id, actor_id):
        """Report whether a role started the selected rotation.

        Args:
            account_id: Expected character owner.
            role_id: Character starting the circuit.
            mission_id: Requested root of the daily family.
            actor_id: Merchant at the starting position.

        Returns:
            True when both the admission and the bound item were saved.
        """
        return self.start(account_id, role_id, mission_id, actor_id) is not None

    def start(self, account_id, role_id, mission_id, actor_id, *, expected_scene=None):
        """Grant exactly one starting token for the selected rotation.

        Args:
            account_id: Expected character owner.
            role_id: Character starting the circuit.
            mission_id: Requested root of the daily family.
            actor_id: Merchant at the starting position.
            expected_scene: Acknowledged live scene for a native request.

        Returns:
            Committed backpack changes, or None when admission was refused.
        """
        step = self.steps.get(mission_id) if type(mission_id) is int else None
        if type(role_id) is not int or role_id <= 0 or not step or step.predecessor_mission_id is not None:
            return None
        family = self.cycle.statistics_id
        with self.game.world.transaction(write=True) as database:
            role = owned_role(database, account_id, role_id)
            if not self._at_contact(database, role, step.giver, actor_id, expected_scene=expected_scene):
                return None
            now, day = self._calendar_time()
            prior = mission_periods.latest(database, role_id, family)
            try:
                offer = entry_offer(self.cycle, role_id, role["level"], now, prior, day=day)
            except ValueError:
                return None
            if offer.kind != "start_candidate" or offer.root_mission_id != mission_id:
                return None
            slots = add_items(database, role_id, self.game.bag, step.debit.item_id, 1, bound=True)
            if not slots:
                return None
            (item,) = slots.values()
            if not mission_periods.begin(database, role_id, family, day, mission_id, item.guid):
                database.rollback()
                return None
            return TradeReceipt(role, slots)

    def active_step(self, database, role, mission_id, token_guid):
        """Check the original rotation and the exact step before travel or payment.

        A later day may resume the old rotation. A changed schedule or a
        receipt dated in the future must not grant passage or pay a reward.

        Args:
            database: Transaction containing the courier operation.
            role: Stored character at the confirmed merchant contact.
            mission_id: Requested stage of the active exchange.
            token_guid: Issued instance expected for this stage.

        Returns:
            The matching period state or None if the schedule or item differs.
        """
        if type(mission_id) is not int or mission_id <= 0 or type(token_guid) is not int or token_guid <= 0:
            return None
        current = self._active_attempt(database, role, mission_id)
        return current if current is not None and current.token_guid == token_guid else None

    def active_mission(self, database, role):
        """Read the single resumable exchange to include in the native quest log.

        Args:
            database: Read transaction holding the latest attempt.
            role: Authenticated character whose quest log is requested.

        Returns:
            Active step ID, or None when no valid attempt is open.
        """
        current = self._active_attempt(database, role)
        return current.next_mission_id if current is not None else None

    def _active_attempt(self, database, role, mission_id=None):
        """Check that the persisted rotation still owns the requested step.

        Args:
            database: Transaction containing the attempt.
            role: Stored character used for admission checks.
            mission_id: Expected step, or None to read any active step.

        Returns:
            Valid saved attempt, or None when no current attempt matches.
        """
        current = mission_periods.latest(database, role["id"], self.cycle.statistics_id)
        if (
            current is None
            or current.next_mission_id is None
            or (mission_id is not None and current.next_mission_id != mission_id)
        ):
            return None
        now, day = self._calendar_time()
        try:
            offer = entry_offer(self.cycle, role["id"], role["level"], now, current, day=day)
        except ValueError:
            return None
        return current if offer.kind == "resume" else None

    def report(self, account_id, role_id, mission_id, actor_id, token_guid):
        """Report whether a caller's exact token was exchanged.

        Args:
            account_id: Expected character owner.
            role_id: Character reporting the current step.
            mission_id: Current step of an existing attempt.
            actor_id: Merchant receiving the exchange.
            token_guid: Issued instance from this attempt.

        Returns:
            True only if the step, inventory, experience and silver all changed together.
        """
        if type(token_guid) is not int or token_guid <= 0:
            return False
        return self.exchange(account_id, role_id, mission_id, actor_id, token_guid=token_guid) is not None

    def exchange(self, account_id, role_id, mission_id, actor_id, *, token_guid=None, expected_scene=None):
        """Use the active attempt's token and pay the step in a single transaction.

        Args:
            account_id: Expected character owner.
            role_id: Character reporting the current step.
            mission_id: Current step of an existing attempt.
            actor_id: Merchant receiving the exchange.
            token_guid: Exact instance when the caller supplied one.
            expected_scene: Acknowledged live scene for a native request.

        Returns:
            Committed changes, or None if the attempt or token could not be used.
        """
        step = self.steps.get(mission_id) if type(mission_id) is int else None
        if type(role_id) is not int or role_id <= 0 or not step:
            return None
        if token_guid is not None and (type(token_guid) is not int or token_guid <= 0):
            return None
        with self.game.world.transaction(write=True) as database:
            role = owned_role(database, account_id, role_id)
            if not self._at_contact(database, role, step.recipient, actor_id, expected_scene=expected_scene):
                return None
            current = self._active_attempt(database, role, mission_id)
            if current is None or (token_guid is not None and current.token_guid != token_guid):
                return None
            held = load_bag(database, role_id)
            slot = next((index for index, item in held.items() if item.guid == current.token_guid), None)
            if (
                slot is None
                or not held[slot].bound
                or held[slot].quantity != 1
                or held[slot].item_id != step.debit.item_id
            ):
                return None
            balance = wallet_balance(database, role_id, SILVER_COIN, self.game.wallet_defaults[SILVER_COIN])
            if balance > MAX_BALANCE - step.silver or role["experience"] > MAX_EXPERIENCE - step.experience:
                return None
            consume_item_stack(database, role_id, slot, held[slot], 1)
            guid = None
            slots = {slot: None}
            if step.grant:
                changes = add_items(database, role_id, self.game.bag, step.grant.item_id, 1, bound=True)
                if not changes:
                    database.rollback()
                    return None
                (item,) = changes.values()
                guid = item.guid
                slots.update(changes)
            if not mission_periods.advance(database, current, step.next_mission_id, guid):
                database.rollback()
                return None
            if step.silver:
                balance += step.silver
                save_wallet_balance(database, role_id, SILVER_COIN, balance)
            updated = self.game.credit_experience(database, role, step.experience) if step.experience else role
            updates = ()
            if step.next_mission_id is None:
                updates = tuple(
                    global_growth_missions.credit(
                        self.game, database, role_id, self.game.growth_quests.get("finish_trade_cycle", ())
                    )
                )
            return TradeReceipt(
                updated, slots, balance if step.silver else None, updated["level"] != role["level"], updates
            )
