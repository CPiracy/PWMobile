"""Persist local guild membership, permissions, relations, and storage."""

import secrets
from sqlite3 import IntegrityError
from time import time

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
    database.executescript("""
        CREATE TABLE IF NOT EXISTS local_guilds (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            leader_id INTEGER NOT NULL UNIQUE REFERENCES characters (id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS local_guild_relationships (
            guild_id INTEGER NOT NULL REFERENCES local_guilds (id) ON DELETE CASCADE,
            character_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
            accepted INTEGER NOT NULL DEFAULT 0 CHECK (accepted IN (0, 1)),
            can_invite INTEGER NOT NULL DEFAULT 0 CHECK (can_invite IN (0, 1) AND can_invite <= accepted),
            can_withdraw INTEGER NOT NULL DEFAULT 0 CHECK (can_withdraw IN (0, 1) AND can_withdraw <= accepted),
            storage_officer INTEGER NOT NULL DEFAULT 0 CHECK (storage_officer IN (0, 1) AND storage_officer <= accepted),
            membership_id TEXT,
            accepted_at INTEGER,
            PRIMARY KEY (guild_id, character_id)
        );
        CREATE UNIQUE INDEX IF NOT EXISTS local_guild_members_one_guild
            ON local_guild_relationships (character_id) WHERE accepted = 1;
        CREATE INDEX IF NOT EXISTS local_guild_invitations_by_character
            ON local_guild_relationships (character_id) WHERE accepted = 0;
        CREATE TABLE IF NOT EXISTS local_guild_storage (
            guild_id INTEGER PRIMARY KEY REFERENCES local_guilds (id) ON DELETE CASCADE,
            quantity INTEGER NOT NULL CHECK (quantity >= 0)
        );
        CREATE TABLE IF NOT EXISTS global_guild_storage (
            guid INTEGER PRIMARY KEY CHECK (guid > 0),
            guild_id INTEGER NOT NULL REFERENCES local_guilds (id) ON DELETE RESTRICT,
            slot INTEGER NOT NULL CHECK (slot >= 0),
            item_id INTEGER NOT NULL CHECK (item_id BETWEEN 1 AND 2147483647),
            bound INTEGER NOT NULL CHECK (bound = 0),
            quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 2147483647),
            UNIQUE (guild_id, slot)
        );
        CREATE TABLE IF NOT EXISTS local_guild_pacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            first_guild_id INTEGER NOT NULL REFERENCES local_guilds (id) ON DELETE CASCADE,
            second_guild_id INTEGER NOT NULL REFERENCES local_guilds (id) ON DELETE CASCADE,
            proposed_by INTEGER NOT NULL CHECK (proposed_by IN (first_guild_id, second_guild_id)),
            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'active')),
            kind TEXT NOT NULL DEFAULT 'pact' CHECK (kind = 'pact' OR (kind = 'conflict' AND status = 'active')),
            CHECK (first_guild_id < second_guild_id),
            UNIQUE (first_guild_id, second_guild_id)
        );
    """)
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


def membership(database, character_id):
    """Find the guild the character has already joined.

    Args:
        database: SQLite connection in the caller's transaction.
        character_id: Local character being checked.

    Returns:
        The guild row with the member's permissions and known acceptance time,
        or None if the role has no accepted membership.
    """
    return database.execute(
        """
        SELECT guild.id, guild.name, guild.leader_id, link.can_invite,
               (link.can_withdraw OR link.storage_officer) AS can_withdraw, link.accepted_at, link.membership_id
        FROM local_guild_relationships AS link JOIN local_guilds AS guild ON guild.id = link.guild_id
        WHERE link.character_id = ? AND link.accepted = 1
    """,
        (character_id,),
    ).fetchone()


def single_active_alliance(database, guild_id):
    """Read the other guild when exactly one active alliance can be shown.

    Args:
        database: SQLite connection in the caller's read transaction.
        guild_id: Confirmed guild of the role requesting the snapshot.

    Returns:
        The allied guild's ID and name, or None without a unique active pact.
    """
    allies = database.execute(
        """
        SELECT ally.id, ally.name FROM local_guild_pacts AS pact
        JOIN local_guilds AS ally ON ally.id = CASE
            WHEN pact.first_guild_id = ? THEN pact.second_guild_id ELSE pact.first_guild_id END
        WHERE pact.kind = 'pact' AND pact.status = 'active'
          AND (pact.first_guild_id = ? OR pact.second_guild_id = ?)
        LIMIT 2
    """,
        (guild_id, guild_id, guild_id),
    ).fetchall()
    return tuple(allies[0]) if len(allies) == 1 else None


def storage_quantity(database, guild_id):
    """Read the number of supplies in one guild's store.

    Args:
        database: SQLite connection in the caller's transaction.
        guild_id: Identifier of the guild.

    Returns:
        Quantity in storage, or zero for a guild without a stock entry.
    """
    row = database.execute("SELECT quantity FROM local_guild_storage WHERE guild_id = ?", (guild_id,)).fetchone()
    return row[0] if row is not None else 0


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


def save_storage(database, guild_id, quantity):
    """Save stock within the transaction that changes the character's bag.

    Args:
        database: SQLite connection in the caller's write transaction.
        guild_id: Guild whose stock is changing.
        quantity: Remaining number of supplies.

    Raises:
        IntegrityError: The stock row was not written.
    """
    saved = database.execute(
        """
        INSERT INTO local_guild_storage (guild_id, quantity) VALUES (?, ?)
        ON CONFLICT (guild_id) DO UPDATE SET quantity = excluded.quantity
    """,
        (guild_id, quantity),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save guild storage")


def members(database, guild_id):
    """Query the accepted roster in character order.

    Args:
        database: The open SQLite connection for the world.
        guild_id: The saved guild identifier.

    Returns:
        A cursor over accepted characters and their assigned permissions.
    """
    return database.execute(
        """
        SELECT member.id, member.name, link.can_invite, link.storage_officer, link.membership_id,
               (link.can_withdraw OR link.storage_officer) AS can_withdraw
        FROM local_guild_relationships AS link JOIN characters AS member ON member.id = link.character_id
        WHERE link.guild_id = ? AND link.accepted = 1
        ORDER BY member.id
    """,
        (guild_id,),
    )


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
        relations = database.execute(
            """
            SELECT id, first_guild_id, second_guild_id, proposed_by, status, kind FROM local_guild_pacts
            WHERE first_guild_id = ? OR second_guild_id = ? ORDER BY id
        """,
            (current["id"], current["id"]),
        )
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
    invitations = database.execute(
        """
        SELECT guild.id, guild.name
        FROM local_guild_relationships AS link JOIN local_guilds AS guild ON guild.id = link.guild_id
        WHERE link.character_id = ? AND link.accepted = 0
        ORDER BY guild.id
    """,
        (character_id,),
    )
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
    guild_id = database.execute(
        "INSERT INTO local_guilds (name, leader_id) VALUES (?, ?)", (name, character_id)
    ).lastrowid
    database.execute(
        """
        INSERT INTO local_guild_relationships (guild_id, character_id, accepted, can_invite, membership_id, accepted_at)
        VALUES (?, ?, 1, 1, ?, ?)
    """,
        (guild_id, character_id, secrets.token_hex(16), int(clock())),
    )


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
    changed = database.execute(
        """
        UPDATE local_guild_relationships SET accepted = 1, membership_id = ?, accepted_at = ?
        WHERE guild_id = ? AND character_id = ? AND accepted = 0
    """,
        (secrets.token_hex(16), int(clock()), guild_id, character_id),
    )
    require(changed.rowcount == 1, "guild_invitation_not_found", 404)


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
    other = database.execute(
        "SELECT 1 FROM characters WHERE id = ? AND account_id <> ?", (target, account_id)
    ).fetchone()
    require(other is not None, "character_not_found", 404)
    require(membership(database, target) is None, "target_already_in_guild")
    inserted = database.execute(
        """
        INSERT INTO local_guild_relationships (guild_id, character_id) VALUES (?, ?)
        ON CONFLICT (guild_id, character_id) DO NOTHING
    """,
        (current["id"], target),
    )
    require(inserted.rowcount == 1, "guild_invitation_exists")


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
        other = database.execute(
            """
            SELECT 1 FROM local_guild_relationships WHERE guild_id = ? AND accepted = 1 AND character_id <> ?
        """,
            (guild_id, character_id),
        ).fetchone()
        require(other is None, "guild_has_members")
        auctions = database.execute("""
            SELECT 1 FROM sqlite_master WHERE type='table' AND name='lab_auction_event_rewards'
        """).fetchone()
        if auctions:
            pending = database.execute(
                """
                SELECT 1 FROM lab_auction_event_rewards e
                JOIN lab_auction_bid_lots l ON l.id = e.lot_id
                WHERE e.guild_id = ? AND l.closed_at IS NULL LIMIT 1
            """,
                (guild_id,),
            ).fetchone()
            require(pending is None, "guild_auction_pending")
        stack = database.execute("SELECT 1 FROM global_guild_storage WHERE guild_id = ? LIMIT 1", (guild_id,))
        require(storage_quantity(database, guild_id) == 0 and stack.fetchone() is None, "guild_storage_not_empty")
        database.execute("DELETE FROM local_guilds WHERE id = ?", (guild_id,))
    else:
        database.execute(
            "DELETE FROM local_guild_relationships WHERE guild_id = ? AND character_id = ?", (guild_id, character_id)
        )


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
        require(
            database.execute("SELECT 1 FROM local_guilds WHERE id = ?", (target,)).fetchone() is not None,
            "guild_not_found",
            404,
        )
        pair = tuple(sorted((guild_id, target)))
        existing = database.execute(
            """
            SELECT kind FROM local_guild_pacts WHERE first_guild_id = ? AND second_guild_id = ?
        """,
            pair,
        ).fetchone()
        if existing is not None:
            raise RuleError(f"guild_{existing['kind']}_exists")
        status = "active" if kind == "conflict" else "pending"
        changed = database.execute(
            """
            INSERT INTO local_guild_pacts (first_guild_id, second_guild_id, proposed_by, kind, status)
            VALUES (?, ?, ?, ?, ?)
        """,
            (*pair, guild_id, kind, status),
        )
    else:
        pact = database.execute(
            """
            SELECT proposed_by, status FROM local_guild_pacts
            WHERE id = ? AND kind = ? AND (first_guild_id = ? OR second_guild_id = ?)
        """,
            (target, kind, guild_id, guild_id),
        ).fetchone()
        require(pact is not None, f"guild_{kind}_not_found", 404)
        if action == "accept_pact":
            require(guild_id != pact["proposed_by"], "guild_pact_recipient_required", 403)
            require(pact["status"] == "pending", "guild_pact_not_pending")
            changed = database.execute("UPDATE local_guild_pacts SET status = 'active' WHERE id = ?", (target,))
        else:
            changed = database.execute("DELETE FROM local_guild_pacts WHERE id = ?", (target,))
    if changed.rowcount != 1:
        raise IntegrityError("Could not change the guild relation")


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
        database.execute(
            "DELETE FROM local_guild_relationships WHERE character_id = ? AND accepted = 0", (character_id,)
        )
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
    changed = database.execute(
        f"""
        UPDATE local_guild_relationships SET {column} = ?
        WHERE guild_id = ? AND character_id = ? AND accepted = 1 AND character_id <> ?
    """,
        (allowed, current["id"], target, character_id),
    )
    require(changed.rowcount == 1, "guild_member_not_found", 404)
