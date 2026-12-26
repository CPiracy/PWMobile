"""Handle personal material deliveries and claims at the guild supply desk."""

from dataclasses import dataclass
from hashlib import sha256

from pwm.db import craft, guild
from pwm.db import guild_supplies as store
from pwm.db.errors import IntegrityError
from pwm.db.roles import owned_role
from pwm.game import global_mentor_results
from pwm.game.global_inventory import spend_material
from pwm.game.global_missions import MissionArea, MissionNpc
from pwm.game.global_world_time import world_day
from pwm.protocol.catalog import command_type, exact_arguments

REQUEST_BOARD, BOARD = 11857, 10045
DELIVER, CHANGED = 11377, 10582
CLAIM, PAID = 11001, 12346


@dataclass(frozen=True)
class Delivery:
    """Committed effects to send after the world transaction has succeeded."""

    snapshot: object
    slot: int | None = None
    inventory: dict | None = None
    contribution: int | None = None
    objectives: tuple = ()


class SupplyBoard:
    """A fixed daily supply list with individual, membership-bound receipts."""

    def __init__(self, server, profile):
        """Check contact, balance and single-stack reachability before play.

        Args:
            server: Configured game with the active guild base and inventory.
            profile: Validated daily materials and reward thresholds.

        Raises:
            ValueError: A required catalog, item, balance or contact is missing.
        """
        board = server.guild_commissions
        if board is None or server.bag is None or server.starting_contribution is None:
            raise ValueError("Guild supplies need a base, a bag and a Contribution balance")
        for item in profile.slots:
            stack = server.bag.items.get(item.item_id)
            if stack is None or item.quantity > stack.max_stack:
                raise ValueError(f"Guild supply {item.item_id} must fit in one configured stack")
        actors = [npc for npc in board.base.npcs if npc.data_id == profile.npc_id]
        if len(actors) != 1:
            raise ValueError("The supply contact must be unique in the guild base")
        self.contact = MissionNpc(
            profile.npc_id, board.base.class_id, MissionArea(tuple(actors[0].position), profile.radius)
        )
        self.profile = profile
        self.catalog = sha256(profile.model_dump_json().encode()).hexdigest()

    def snapshot(self, filled, claimed, *, open_ui):
        """Project the authoritative personal board using the advertised one-based slot numbers.

        Args:
            filled: Bit set for each complete supply.
            claimed: Highest paid milestone.
            open_ui: Whether this is an explicit panel request.

        Returns:
            A complete native board, including per-slot guild contributions.
        """
        result = command_type(BOARD)(f2=0, f3=claimed, f4=open_ui)
        for index, slot in enumerate(self.profile.slots):
            quantity = slot.quantity if filled & (1 << index) else 0
            result.f1.add(f1=index + 1, f2=slot.item_id, f3=quantity, f4=slot.quantity)
            result.f5.append(0)
            result.f6.append(0)
            result.f7.append(slot.contribution)
        return result

    def select(self, number, request, payload, filled, claimed):
        """Resolve a single supply or all unlocked, unpaid bonuses.

        Args:
            number: Native command to apply.
            request: Parsed arguments of a delivery or claim.
            payload: Original command bytes.
            filled: Bit set for each complete supply.
            claimed: Highest paid milestone.

        Returns:
            Slot index or None, proposed progress and credit, or None for an invalid action.
        """
        if number == DELIVER and exact_arguments(request, payload, request.f1, request.f2):
            index = request.f2 - 1
            if not 0 < request.f1 < 2**63 or not 0 <= index < len(self.profile.slots) or filled & (1 << index):
                return None
            return index, filled | (1 << index), claimed, self.profile.slots[index].contribution
        if number == CLAIM and not payload:
            unlocked = sum(step.delivered <= filled.bit_count() for step in self.profile.rewards)
            if unlocked > claimed:
                award = sum(step.contribution for step in self.profile.rewards[claimed:unlocked])
                return None, filled, unlocked, award
        return None

    def handle(self, database, handler, number, request, payload):
        """Validate scene, role and day before applying a single native request.

        Args:
            database: World transaction for the whole operation.
            handler: Connection with an acknowledged base.
            number: Native command.
            request: Decoded request fields.
            payload: Original command bytes.

        Returns:
            Effects to publish after commit, or None on refusal.
        """
        server = handler.server
        role = owned_role(database, handler.account.id, handler.role_id)
        if (
            not server.guild_commissions.in_base(database, role, handler.scene)
            or role["level"] < self.profile.minimum_level
            or not server.saved_mission_contact_reached(database, role, handler.scene, self.contact)
        ):
            return None
        day = world_day(server.world.clock())
        member = guild.membership(database, role["id"])["membership_id"]
        row = store.current(database, role["id"], day)
        if row and (row["membership"] != member or row["catalog"] != self.catalog):
            return None
        filled = row["filled"] if row else 0
        claimed = row["claimed"] if row else 0
        if number == REQUEST_BOARD and not payload:
            return Delivery(self.snapshot(filled, claimed, open_ui=True))
        action = self.select(number, request, payload, filled, claimed)
        if action is None:
            return None
        index, filled, claimed, award = action
        balance = craft.contribution_balance(database, role["id"], server.starting_contribution) + award
        if balance >= 2**31:
            return None
        inventory = None
        if index is not None:
            item = self.profile.slots[index]
            inventory = spend_material(
                database, role["id"], item.item_id, item.quantity, selected=[(request.f1, item.quantity)]
            )
            if inventory is None:
                return None
        result = store.advance(
            database,
            row,
            role_id=role["id"],
            day=day,
            membership=member,
            catalog=self.catalog,
            filled=filled,
            claimed=claimed,
        )
        if result is None:
            raise IntegrityError("Concurrent guild supply update")
        craft.save_craft_contribution(database, role["id"], balance)
        updates = ()
        if number == CLAIM and claimed == len(self.profile.rewards):
            updates = global_mentor_results.record(
                server, database, role["id"], global_mentor_results.CRAZY_STONE, result
            )
        return Delivery(self.snapshot(filled, claimed, open_ui=False), index, inventory, balance, updates)
