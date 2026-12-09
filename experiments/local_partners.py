"""Persist consent and exclusive partnerships in the tutorial world."""

from sqlite3 import IntegrityError

from local_rules import require


def initialize(database):
    """Create or migrate the local partnership table in the world database.

    An auto-incrementing ID identifies each proposal even after the roles
    decline or end it and make a new one. Existing proposals have no deadline.

    Args:
        database: SQLite connection used to initialize the local world.
    """
    with database:
        database.execute("BEGIN IMMEDIATE")
        database.execute("""
            CREATE TABLE IF NOT EXISTS local_partnerships (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                proposer_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
                recipient_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
                accepted INTEGER NOT NULL DEFAULT 0 CHECK (accepted IN (0, 1)),
                expires_at REAL,
                CHECK (proposer_id <> recipient_id)
            )
        """)
        columns = {row["name"] for row in database.execute("PRAGMA table_info(local_partnerships)")}
        if "expires_at" not in columns:
            database.execute("ALTER TABLE local_partnerships ADD COLUMN expires_at REAL")
        database.execute("""
            CREATE TABLE IF NOT EXISTS local_partnership_appointments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                partnership_id INTEGER NOT NULL REFERENCES local_partnerships (id) ON DELETE CASCADE,
                guest_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
                starts_at INTEGER NOT NULL,
                ends_at INTEGER NOT NULL CHECK (ends_at > starts_at)
            )
        """)


def configure_appointment(slot):
    """Validate and copy the optional authored appointment window in Unix seconds."""
    if slot is None:
        return None
    if (not isinstance(slot, dict) or slot.keys() != {"starts_at", "ends_at"}
            or any(type(value) is not int for value in slot.values())
            or not 0 <= slot["starts_at"] < slot["ends_at"] < 2**53):
        raise ValueError("Invalid partnership appointment: expected increasing integer Unix seconds")
    return slot.copy()


def appointment(database, character_id, now, slot, body=None):
    """Read or update the calendar slot for a selected role in the caller's transaction."""
    pair = database.execute("""
        SELECT id, proposer_id, recipient_id FROM local_partnerships
        WHERE accepted = 1 AND (proposer_id = ?1 OR recipient_id = ?1)
    """, (character_id,)).fetchone()
    current = database.execute("""
        SELECT id, partnership_id, guest_id, starts_at, ends_at FROM local_partnership_appointments
        WHERE ends_at > ?
    """, (now,)).fetchone()
    if body is not None:
        current = change_appointment(database, now, slot, pair, current, body)
    if current is None:
        if pair is not None and now < slot["starts_at"]:
            return {**slot, "reservation_id": None, "guest_id": None, "can_enter": False}
    elif character_id == current["guest_id"] or (pair is not None and pair["id"] == current["partnership_id"]):
        return {
            "reservation_id": current["id"], "guest_id": current["guest_id"],
            "starts_at": current["starts_at"], "ends_at": current["ends_at"],
            "can_enter": current["starts_at"] <= now < current["ends_at"],
        }
    return None


def change_appointment(database, now, slot, pair, current, body):
    """Reserve or cancel the calendar slot inside an immediate transaction."""
    action = body.get("action")
    field = "guest_id" if action == "reserve" else "reservation_id"
    target = body.get(field)
    require(action in ("reserve", "cancel") and body.keys() == {"action", field}
            and type(target) is int and 0 < target < 2**63, "invalid_appointment_action", 400)
    owns_reservation = current is not None and pair is not None and current["partnership_id"] == pair["id"]
    if action == "cancel":
        require(owns_reservation and current["id"] == target, "appointment_not_found", 404)
        removed = database.execute("DELETE FROM local_partnership_appointments WHERE id = ?", (target,))
        if removed.rowcount != 1:
            raise IntegrityError("Could not cancel partnership appointment")
        return None

    require(pair is not None, "accepted_partnership_required", 403)
    if current is not None:
        require(owns_reservation and current["guest_id"] == target, "appointment_unavailable")
        return current

    require(now < slot["starts_at"], "appointment_unavailable")
    require(target not in (pair["proposer_id"], pair["recipient_id"]), "invalid_appointment_guest", 400)
    guest = database.execute("SELECT 1 FROM characters WHERE id = ?", (target,)).fetchone()
    require(guest is not None, "character_not_found", 404)
    database.execute("DELETE FROM local_partnership_appointments WHERE ends_at <= ?", (now,))
    saved = database.execute("""
        INSERT INTO local_partnership_appointments (partnership_id, guest_id, starts_at, ends_at)
        VALUES (?, ?, ?, ?)
    """, (pair["id"], target, slot["starts_at"], slot["ends_at"]))
    if saved.rowcount != 1:
        raise IntegrityError("Could not reserve partnership appointment")
    return {**slot, "id": saved.lastrowid, "partnership_id": pair["id"], "guest_id": target}


def snapshot(database, character_id, now):
    """Return the active partnership and live proposals visible to a role.

    Args:
        database: SQLite connection in the caller's transaction.
        character_id: Role entitled to view its own relationships.
        now: Current server time in Unix seconds.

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
        WHERE (pair.proposer_id = :role OR pair.recipient_id = :role)
          AND (pair.expires_at IS NULL OR pair.expires_at > :now)
        ORDER BY pair.id
    """, {"role": character_id, "now": now}):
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


def propose(database, character_id, account_id, target, now, proposal_seconds):
    """Record a private proposal between available roles of different accounts.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        character_id: Role making the proposal.
        account_id: Account in the active session.
        target: Role to invite.
        now: Current server time in Unix seconds.
        proposal_seconds: Lifetime of a new proposal, or None for no deadline.

    Raises:
        RuleError: A role is unavailable or the pair already has a proposal.
        IntegrityError: A required proposal write did not take effect.
    """
    require(target != character_id, "invalid_partner_target", 400)
    other = database.execute("SELECT 1 FROM characters WHERE id = ? AND account_id <> ?",
                             (target, account_id)).fetchone()
    require(other is not None, "character_not_found", 404)
    require_available(database, character_id, target)
    database.execute("""
        DELETE FROM local_partnerships
        WHERE expires_at <= ?3
          AND ((proposer_id = ?1 AND recipient_id = ?2) OR (proposer_id = ?2 AND recipient_id = ?1))
    """, (character_id, target, now))
    pending = database.execute("""
        SELECT 1 FROM local_partnerships
        WHERE (proposer_id = ?1 AND recipient_id = ?2) OR (proposer_id = ?2 AND recipient_id = ?1)
    """, (character_id, target)).fetchone()
    require(pending is None, "partnership_proposal_exists")
    expires_at = None if proposal_seconds is None else now + proposal_seconds
    saved = database.execute("""
        INSERT INTO local_partnerships (proposer_id, recipient_id, expires_at) VALUES (?, ?, ?)
    """, (character_id, target, expires_at))
    if saved.rowcount != 1:
        raise IntegrityError("Could not save partnership proposal")


def apply(database, character_id, account_id, body, now, proposal_seconds):
    """Settle an action using the selected role and current proposal ID.

    Acceptance and removal of competing proposals run in one write
    transaction so simultaneous acceptances cannot establish two partners.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        character_id: Acting role in the authenticated session.
        account_id: Account that owns the acting role.
        body: Action and target role ID for propose, or proposal ID otherwise.
        now: Current server time in Unix seconds.
        proposal_seconds: Lifetime of a new proposal, or None for no deadline.

    Raises:
        RuleError: The action, role, or proposal cannot be used.
        IntegrityError: The partnership change could not be saved.
    """
    action, target = body.get("action"), body.get("target")
    require(body.keys() == {"action", "target"} and action in ("propose", "accept", "decline", "cancel", "end")
            and type(target) is int and 0 < target < 2**63, "invalid_partnership_action", 400)
    if action == "propose":
        propose(database, character_id, account_id, target, now, proposal_seconds)
        return
    proposal = database.execute("""
        SELECT proposer_id, recipient_id, accepted FROM local_partnerships
        WHERE id = ?1 AND (proposer_id = ?2 OR recipient_id = ?2)
          AND (expires_at IS NULL OR expires_at > ?3)
    """, (target, character_id, now)).fetchone()
    require(proposal is not None, "partnership_not_found", 404)
    proposer_id, recipient_id, accepted = proposal
    required_actor = proposer_id if action == "cancel" else recipient_id
    require((action == "end" and accepted) or
            (action != "end" and not accepted and character_id == required_actor),
            "partnership_not_found", 404)
    if action == "accept":
        require_available(database, proposer_id, recipient_id)
        changed = database.execute(
            "UPDATE local_partnerships SET accepted = 1, expires_at = NULL WHERE id = ?", (target,),
        )
        database.execute("""
            DELETE FROM local_partnerships
            WHERE accepted = 0 AND (proposer_id IN (?1, ?2) OR recipient_id IN (?1, ?2))
        """, (proposer_id, recipient_id))
    else:
        changed = database.execute("DELETE FROM local_partnerships WHERE id = ?", (target,))
    if changed.rowcount != 1:
        raise IntegrityError("Could not save partnership change")
