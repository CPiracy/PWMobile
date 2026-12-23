"""Execute daily exchanges against a saved role, a grounded NPC and a specific bound item."""

from datetime import datetime, timezone

from pwm.config.mission_trade_cycle import TradeCycle, entry_offer
from pwm.db import mission_periods
from pwm.db.roles import owned_role
from pwm.db.wallet import save_wallet_balance, wallet_balance
from pwm.game.global_inventory import add_items, consume_item_stack, load_bag
from pwm.game.global_missions import MAX_EXPERIENCE, MissionArea
from pwm.game.global_shop import MAX_BALANCE, SILVER_COIN


class TradeOffice:
    """Apply a validated daily circuit without accepting offline review documents."""

    def __init__(self, game, cycle):
        """Check token isolation and bind the actual public merchants for the whole family.

        Args:
            game: World providing the clock, maps, inventory and progression.
            cycle: Validated exchange schedule with explicit local prices.

        Raises:
            ValueError: A contact, inventory entry or reward channel is unusable.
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
        with game.world.transaction(write=True) as database:
            mission_periods.initialize(database)

    def _at_contact(self, database, role, contact, actor_id):
        """Check the persisted position against the configured NPC, line and walkable area.

        Args:
            database: Transaction including the role and any public line assignment.
            role: Stored character or None for a mismatched account.
            contact: Selected giver or recipient.
            actor_id: Requested actor instance.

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
            and scene.accepts_saved_position(position, role["ground_profile"])
            and scene.reaches_objective(position, area)
        )

    def begin(self, account_id, role_id, mission_id, actor_id):
        """Grant exactly one starting token for the selected UTC rotation.

        Args:
            account_id: Expected character owner.
            role_id: Character starting the circuit.
            mission_id: Requested root of the daily family.
            actor_id: Merchant at the starting position.

        Returns:
            True after both the admission and the bound item have been saved.
        """
        step = self.steps.get(mission_id) if type(mission_id) is int else None
        if type(role_id) is not int or role_id <= 0 or not step or step.predecessor_mission_id is not None:
            return False
        family = self.cycle.statistics_id
        with self.game.world.transaction(write=True) as database:
            role = owned_role(database, account_id, role_id)
            if not self._at_contact(database, role, step.giver, actor_id):
                return False
            now = datetime.fromtimestamp(self.game.world.clock(), timezone.utc)
            prior = mission_periods.latest(database, role_id, family)
            if prior and (prior.next_mission_id is not None or prior.start_day >= now.date()):
                return False
            try:
                offer = entry_offer(self.cycle, role_id, role["level"], now, prior)
            except ValueError:
                return False
            if offer.kind != "start_candidate" or offer.root_mission_id != mission_id:
                return False
            slots = add_items(database, role_id, self.game.bag, step.debit.item_id, 1, bound=True)
            if not slots:
                return False
            (item,) = slots.values()
            if not mission_periods.begin(database, role_id, family, now.date(), mission_id, item.guid):
                database.rollback()
                return False
            return True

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
        current = mission_periods.latest(database, role["id"], self.cycle.statistics_id)
        if current is None or (current.next_mission_id, current.token_guid) != (mission_id, token_guid):
            return None
        now = datetime.fromtimestamp(self.game.world.clock(), timezone.utc)
        try:
            offer = entry_offer(self.cycle, role["id"], role["level"], now, current)
        except ValueError:
            return None
        return current if offer.kind == "resume" else None

    def report(self, account_id, role_id, mission_id, actor_id, token_guid):
        """Replace one specific bound token and pay the step in a single transaction.

        Args:
            account_id: Expected character owner.
            role_id: Character reporting the current step.
            mission_id: Current step of an existing attempt.
            actor_id: Merchant receiving the exchange.
            token_guid: Issued instance from this attempt.

        Returns:
            True only if the step, inventory, experience and silver all changed together.
        """
        step = self.steps.get(mission_id) if type(mission_id) is int else None
        if type(role_id) is not int or role_id <= 0 or not step or type(token_guid) is not int or token_guid <= 0:
            return False
        with self.game.world.transaction(write=True) as database:
            role = owned_role(database, account_id, role_id)
            if not self._at_contact(database, role, step.recipient, actor_id):
                return False
            current = self.active_step(database, role, mission_id, token_guid)
            if current is None:
                return False
            held = load_bag(database, role_id)
            slot = next((index for index, item in held.items() if item.guid == token_guid), None)
            if (
                slot is None
                or not held[slot].bound
                or held[slot].quantity != 1
                or held[slot].item_id != step.debit.item_id
            ):
                return False
            balance = wallet_balance(database, role_id, SILVER_COIN, self.game.wallet_defaults[SILVER_COIN])
            if balance > MAX_BALANCE - step.silver or role["experience"] > MAX_EXPERIENCE - step.experience:
                return False
            consume_item_stack(database, role_id, slot, held[slot], 1)
            guid = None
            if step.grant:
                changes = add_items(database, role_id, self.game.bag, step.grant.item_id, 1, bound=True)
                if not changes:
                    database.rollback()
                    return False
                (item,) = changes.values()
                guid = item.guid
            if not mission_periods.advance(database, current, step.next_mission_id, guid):
                database.rollback()
                return False
            if step.silver:
                save_wallet_balance(database, role_id, SILVER_COIN, balance + step.silver)
            if step.experience:
                self.game.credit_experience(database, role, step.experience)
            return True
