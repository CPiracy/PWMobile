"""Persist local guild membership, permissions, relations, and storage."""

import secrets
from time import time

from pwm.db import guild as store
from pwm.db.guild import members as members
from pwm.db.guild import membership as membership
from pwm.db.guild import save_storage as save_storage
from pwm.db.guild import single_active_alliance as single_active_alliance
from pwm.db.guild import storage_quantity as storage_quantity
from pwm.db.roles import account_for_role
from pwm.game.local_rules import RuleError, require

STORAGE_ACTIONS = {"guild_deposit", "guild_withdraw"}
RELATION_ACTIONS = {"propose_pact", "accept_pact", "end_pact", "declare_conflict", "end_conflict"}


def initialize(database):
    """Create guild, membership, storage, and pact tables for the local world.

    Existing memberships retain their invitation rights and start without a
    delegated withdrawal right. Their original acceptance time remains unknown.

    Args:
        database: SQLite connection used to initialize the local world.
    """
    database.executescript(store.SCHEMA)
    with database:
        database.execute("BEGIN IMMEDIATE")
        columns = {row["name"] for row in database.execute("PRAGMA table_info(local_guild_relationships)")}
        if "can_withdraw" not in columns:
            database.execute("""
                ALTER TABLE local_guild_relationships ADD COLUMN can_withdraw INTEGER NOT NULL DEFAULT 0
                CHECK (can_withdraw IN (0, 1) AND can_withdraw <= accepted)
            """)
        if "storage_officer" not in columns:
            database.execute("""
                ALTER TABLE local_guild_relationships ADD COLUMN storage_officer INTEGER NOT NULL DEFAULT 0
                CHECK (storage_officer IN (0, 1) AND storage_officer <= accepted)
            """)
        if "membership_id" not in columns:
            database.execute("ALTER TABLE local_guild_relationships ADD COLUMN membership_id TEXT")
            database.execute("""
                UPDATE local_guild_relationships SET membership_id = lower(hex(randomblob(16))) WHERE accepted = 1
            """)
        if "accepted_at" not in columns:
            database.execute("ALTER TABLE local_guild_relationships ADD COLUMN accepted_at INTEGER")
        columns = {row["name"] for row in database.execute("PRAGMA table_info(local_guild_pacts)")}
        if "kind" not in columns:
            database.execute("""
                ALTER TABLE local_guild_pacts ADD COLUMN kind TEXT NOT NULL DEFAULT 'pact'
                CHECK (kind = 'pact' OR (kind = 'conflict' AND status = 'active'))
            """)


def storage_view(database, character_id, item_id):
    """Read storage only for a current member of the owning guild.

    Args:
        database: SQLite connection in the caller's transaction.
        character_id: Local character accessing storage.
        item_id: Configured supply item identifier.

    Returns:
        The character's guild stock and permission to withdraw.

    Raises:
        local_rules.RuleError: The character has no accepted membership.
    """
    current = membership(database, character_id)
    require(current is not None, "guild_membership_required", 403)
    guild_id = current["id"]
    return {
        "guild_id": guild_id,
        "item": item_id,
        "quantity": storage_quantity(database, guild_id),
        "can_withdraw": current["leader_id"] == character_id or bool(current["can_withdraw"]),
    }


def snapshot(database, character_id):
    """List pending invitations, the private guild roster, and visible relations.

    Args:
        database: SQLite connection in the caller's transaction.
        character_id: Local character requesting the view.

    Returns:
        The current guild view or None, and a list of pending invitations.
    """
    current = membership(database, character_id)
    guild = None
    if current is not None:
        roster = members(database, current["id"])
        guild = {
            "id": current["id"],
            "name": current["name"],
            "leader_id": current["leader_id"],
            "members": [
                dict(
                    id=member["id"],
                    name=member["name"],
                    can_invite=bool(member["can_invite"]),
                    can_withdraw=member["id"] == current["leader_id"] or bool(member["can_withdraw"]),
                    **({"storage_officer": True} if member["storage_officer"] else {}),
                )
                for member in roster
            ],
        }
        relations = store.relations(database, current["id"])
        for relation in relations:
            view = {
                "id": relation["id"],
                "guild_ids": [relation["first_guild_id"], relation["second_guild_id"]],
                "status": relation["status"],
            }
            if relation["kind"] == "pact":
                guild.setdefault("pacts", []).append(view | {"proposed_by": relation["proposed_by"]})
            else:
                guild.setdefault("conflicts", []).append(view | {"declared_by": relation["proposed_by"]})
    invitations = store.invitations(database, character_id)
    return {"guild": guild, "invitations": [dict(row) for row in invitations]}


def create(database, character_id, proposed_name, *, clock=time):
    """Create a guild and enroll its leader with invitation permission.

    Args:
        database: SQLite connection in an immediate transaction.
        character_id: Local character creating the guild.
        proposed_name: Name supplied by that character's client.
        clock: Callable returning Unix seconds for the founder's membership.

    Raises:
        local_rules.RuleError: The name is invalid.
    """
    name = proposed_name.strip() if isinstance(proposed_name, str) else ""
    require(1 <= len(name) <= 32 and name.isprintable(), "invalid_guild_name", 400)
    store.enroll_leader(database, name, character_id, secrets.token_hex(16), int(clock()))


def accept(database, character_id, guild_id, *, clock=time):
    """Enroll the invited character as a member without invitation permission.

    Args:
        database: SQLite connection in an immediate transaction.
        character_id: Local character accepting an invitation.
        guild_id: Guild ID supplied by the invited character.
        clock: Callable returning Unix seconds when the invitation is accepted.

    Raises:
        local_rules.RuleError: The guild ID or the character's invitation is invalid.
    """
    require(type(guild_id) is int and 0 < guild_id < 2**63, "invalid_guild_id", 400)
    changed = store.accept(database, guild_id, character_id, secrets.token_hex(16), int(clock()))
    require(changed, "guild_invitation_not_found", 404)


def invite(database, current, account_id, target):
    """Record an invitation from a member who currently has invitation permission.

    Args:
        database: SQLite connection in an immediate transaction.
        current: Inviter's membership row.
        account_id: Account that owns the inviting character.
        target: Role ID of the proposed member.

    Raises:
        local_rules.RuleError: Permission is missing or the role cannot be invited.
    """
    require(current["can_invite"], "guild_invite_permission_required", 403)
    other = account_for_role(database, target)
    require(other is not None and other != account_id, "character_not_found", 404)
    require(membership(database, target) is None, "target_already_in_guild")
    require(store.invite(database, current["id"], target), "guild_invitation_exists")


def leave(database, current, character_id):
    """Remove a member or dissolve the guild when its sole member leaves.

    Args:
        database: SQLite connection in an immediate transaction.
        current: Departing character's membership row.
        character_id: Local character leaving the guild.

    Raises:
        local_rules.RuleError: The guild still has members, unsettled rewards or stored supplies.
    """
    guild_id = current["id"]
    if character_id == current["leader_id"]:
        require(not store.has_others(database, guild_id, character_id), "guild_has_members")
        require(not store.has_auction(database, guild_id), "guild_auction_pending")
        require(
            storage_quantity(database, guild_id) == 0 and not store.has_stacks(database, guild_id),
            "guild_storage_not_empty",
        )
        store.dissolve(database, guild_id)
    else:
        store.leave(database, guild_id, character_id)


def change_relation(database, guild_id, action, target):
    """Maintain one pact or conflict for the pair of guilds.

    Resolve acceptance and termination by relation ID and kind.

    Args:
        database: SQLite connection in the authorized leader's write transaction.
        guild_id: Current guild of the authorized leader.
        action: Name of the validated relation command.
        target: Target guild ID for a new relation or the saved relation ID.

    Raises:
        local_rules.RuleError: The target, relation, or requested transition is unavailable.
        IntegrityError: The required change was not stored.
    """
    kind = "conflict" if action in ("declare_conflict", "end_conflict") else "pact"
    if action in ("propose_pact", "declare_conflict"):
        require(guild_id != target, f"guild_{kind}_self_target", 400)
        require(store.guild_exists(database, target), "guild_not_found", 404)
        pair = tuple(sorted((guild_id, target)))
        existing = store.relation(database, pair)
        if existing is not None:
            raise RuleError(f"guild_{existing['kind']}_exists")
        status = "active" if kind == "conflict" else "pending"
        store.propose(database, pair, guild_id, kind, status)
    else:
        pact = store.relation_for(database, guild_id, target, kind)
        require(pact is not None, f"guild_{kind}_not_found", 404)
        if action == "accept_pact":
            require(guild_id != pact["proposed_by"], "guild_pact_recipient_required", 403)
            require(pact["status"] == "pending", "guild_pact_not_pending")
            store.activate(database, target)
        else:
            store.end_relation(database, target)


def apply(database, character_id, account_id, body, *, clock=time):
    """Apply a guild action using the acting character's current membership.

    Only the guild leader can change permissions for another accepted member.

    Args:
        database: SQLite connection in an immediate transaction.
        character_id: Acting local character.
        account_id: Account that owns the acting character.
        body: JSON object describing the guild action.
        clock: Callable returning Unix seconds for newly accepted memberships.

    Raises:
        local_rules.RuleError: An action parameter or membership requirement is invalid.
    """
    action = body.get("action")
    require(
        action
        in (
            "create",
            "accept",
            "invite",
            "set_invite_permission",
            "set_withdraw_permission",
            "leave",
            "set_storage_officer",
            *RELATION_ACTIONS,
        ),
        "invalid_guild_action",
        400,
    )
    current = membership(database, character_id)
    if action in ("create", "accept"):
        require(current is None, "guild_already_joined")
        if action == "create":
            create(database, character_id, body.get("name"), clock=clock)
        else:
            accept(database, character_id, body.get("guild_id"), clock=clock)
        store.clear_invitations(database, character_id)
        return

    require(current is not None, "guild_membership_required")
    if action == "leave":
        leave(database, current, character_id)
        return
    target = body.get("target")
    require(type(target) is int and 0 < target < 2**63, "invalid_guild_target", 400)
    if action == "invite":
        invite(database, current, account_id, target)
        return
    require(character_id == current["leader_id"], "guild_leader_required", 403)
    if action in RELATION_ACTIONS:
        change_relation(database, current["id"], action, target)
        return
    if action == "set_storage_officer":
        column = "storage_officer"
        allowed = body.get("assigned")
        require(type(allowed) is bool, "invalid_storage_officer", 400)
    else:
        permission = "withdraw" if action == "set_withdraw_permission" else "invite"
        column = f"can_{permission}"
        allowed = body.get("allowed")
        require(type(allowed) is bool, f"invalid_{permission}_permission", 400)
    granted = store.grant(database, current["id"], character_id, target, column, allowed)
    require(granted, "guild_member_not_found", 404)
