"""Persist consent and exclusive partnerships in the tutorial world."""

from sqlite3 import IntegrityError

from local_rules import require


def initialize(database):
    """Create the local partnership table in the world database.

    An auto-incrementing ID identifies each proposal even after the roles
    decline or end it and make a new one.

    Args:
        database: SQLite connection used to initialize the local world.
    """
    database.execute("""
        CREATE TABLE IF NOT EXISTS local_partnerships (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proposer_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
            recipient_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
            accepted INTEGER NOT NULL DEFAULT 0 CHECK (accepted IN (0, 1)),
            CHECK (proposer_id <> recipient_id)
        )
    """)


def snapshot(database, character_id):
    """Return partnerships and proposals visible to one player role.

    Args:
        database: SQLite connection in the caller's transaction.
        character_id: Role entitled to view its own relationships.

    Returns:
        The active partnership and the role's incoming and outgoing proposals.
    """
    result = {"partner": None, "incoming": [], "outgoing": []}
    for row in database.execute("""
        SELECT pair.id, pair.proposer_id, pair.accepted, other.id AS role_id, other.name
        FROM local_partnerships AS pair
        JOIN characters AS other ON other.id = CASE
            WHEN pair.proposer_id = :role THEN pair.recipient_id ELSE pair.proposer_id
        END
        WHERE pair.proposer_id = :role OR pair.recipient_id = :role
        ORDER BY pair.id
    """, {"role": character_id}):
        state = {"id": row["id"], "role": {"id": row["role_id"], "name": row["name"]}}
        if row["accepted"]:
            result["partner"] = state
        else:
            direction = "outgoing" if row["proposer_id"] == character_id else "incoming"
            result[direction].append(state)
    return result


def require_available(database, first, second):
    """Require both prospective partners to have no active partnership.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        first: First participating role.
        second: Second participating role.

    Raises:
        RuleError: A role already has an active partner.
    """
    active = database.execute("""
        SELECT 1 FROM local_partnerships
        WHERE accepted = 1 AND (proposer_id IN (?1, ?2) OR recipient_id IN (?1, ?2))
    """, (first, second)).fetchone()
    require(active is None, "partnership_already_active")


def propose(database, character_id, account_id, target):
    """Record a private proposal between available roles of different accounts.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        character_id: Role making the proposal.
        account_id: Account in the active session.
        target: Role to invite.

    Raises:
        RuleError: A role is unavailable or the pair already has a proposal.
        IntegrityError: A required proposal write did not take effect.
    """
    require(target != character_id, "invalid_partner_target", 400)
    other = database.execute("SELECT 1 FROM characters WHERE id = ? AND account_id <> ?",
                             (target, account_id)).fetchone()
    require(other is not None, "character_not_found", 404)
    require_available(database, character_id, target)
    pending = database.execute("""
        SELECT 1 FROM local_partnerships
        WHERE (proposer_id = ?1 AND recipient_id = ?2) OR (proposer_id = ?2 AND recipient_id = ?1)
    """, (character_id, target)).fetchone()
    require(pending is None, "partnership_proposal_exists")
    saved = database.execute("INSERT INTO local_partnerships (proposer_id, recipient_id) VALUES (?, ?)",
                             (character_id, target))
    if saved.rowcount != 1:
        raise IntegrityError("Could not save partnership proposal")


def apply(database, character_id, account_id, body):
    """Settle an action using the selected role and current proposal ID.

    Acceptance and removal of competing proposals run in one write
    transaction so simultaneous acceptances cannot establish two partners.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        character_id: Acting role in the authenticated session.
        account_id: Account that owns the acting role.
        body: Action and target role ID for propose, or proposal ID otherwise.

    Raises:
        RuleError: The action, role, or proposal cannot be used.
        IntegrityError: The partnership change could not be saved.
    """
    action, target = body.get("action"), body.get("target")
    require(body.keys() == {"action", "target"} and action in ("propose", "accept", "decline", "cancel", "end")
            and type(target) is int and 0 < target < 2**63, "invalid_partnership_action", 400)
    if action == "propose":
        propose(database, character_id, account_id, target)
        return
    proposal = database.execute("""
        SELECT proposer_id, recipient_id, accepted FROM local_partnerships
        WHERE id = ? AND (proposer_id = ? OR recipient_id = ?)
    """, (target, character_id, character_id)).fetchone()
    require(proposal is not None, "partnership_not_found", 404)
    proposer_id, recipient_id, accepted = proposal
    required_actor = proposer_id if action == "cancel" else recipient_id
    require((action == "end" and accepted) or
            (action != "end" and not accepted and character_id == required_actor),
            "partnership_not_found", 404)
    if action == "accept":
        require_available(database, proposer_id, recipient_id)
        changed = database.execute("UPDATE local_partnerships SET accepted = 1 WHERE id = ?", (target,))
        database.execute("""
            DELETE FROM local_partnerships
            WHERE accepted = 0 AND (proposer_id IN (?1, ?2) OR recipient_id IN (?1, ?2))
        """, (proposer_id, recipient_id))
    else:
        changed = database.execute("DELETE FROM local_partnerships WHERE id = ?", (target,))
    if changed.rowcount != 1:
        raise IntegrityError("Could not save partnership change")
