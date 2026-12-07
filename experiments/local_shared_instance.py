"""Keep a group's dungeon state in one durable instance."""

import json
from sqlite3 import IntegrityError

from local_party import party_for
from local_rules import require


def initialize(database):
    database.executescript("""
        CREATE TABLE IF NOT EXISTS party_instances (
            id TEXT PRIMARY KEY NOT NULL,
            party_id INTEGER NOT NULL REFERENCES parties (id) ON DELETE CASCADE,
            scene TEXT NOT NULL,
            deadline INTEGER NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('active', 'cleared', 'timeout')),
            phase TEXT NOT NULL,
            monsters TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS active_instance_by_party
            ON party_instances (party_id) WHERE status = 'active';
    """)


def enter(database, character_id, game, portal):
    """Open or join a group instance through the requested portal.

    The instance must be saved before the caller can save the character's
    position and record a successful entry.

    Args:
        database: SQLite connection in the caller's write transaction.
        character_id: Party member entering the instance.
        game: Campaign state of the entering character.
        portal: Identifier of the entrance used by the character.

    Raises:
        local_rules.RuleError: The character or portal does not meet the entry rules.
        IntegrityError: The shared instance was not recorded.
    """
    party = party_for(database, character_id)
    require(party is not None, "party_required")
    require(game.data["instance"] is None, "use_instance_exit")
    party_id = party["id"]
    database.execute("""
        UPDATE party_instances SET status = 'timeout'
        WHERE party_id = ? AND status = 'active' AND deadline <= ?
    """, (party_id, game.now))
    active = database.execute("""
        SELECT id, scene, deadline, phase, monsters FROM party_instances
        WHERE party_id = ? AND status = 'active'
    """, (party_id,)).fetchone()
    require(active is not None or party["leader_id"] == character_id, "leader_required")
    game.apply("travel", portal, None)
    instance = game.data["instance"]
    require(instance is not None, "not_instance_portal")
    instance["party_id"] = party_id
    if active is not None:
        require(active["scene"] == game.data["scene"], "party_instance_already_active")
        for field in ("id", "deadline", "phase"):
            instance[field] = active[field]
        game.data["monsters"] = json.loads(active["monsters"])
        return
    saved = database.execute("""
        INSERT INTO party_instances (id, party_id, scene, deadline, status, phase, monsters)
        VALUES (?, ?, ?, ?, 'active', ?, ?)
    """, (instance["id"], party_id, game.data["scene"], instance["deadline"], instance["phase"],
          json.dumps(game.data["monsters"])))
    if saved.rowcount != 1:
        raise IntegrityError("Could not save the party instance")


def publish_combat(database, game):
    instance = game.data["instance"]
    if instance and "party_id" in instance:
        status = "cleared" if instance["status"] == "cleared" else "active"
        database.execute("""
            UPDATE party_instances SET status = ?, phase = ?, monsters = ?
            WHERE id = ?
        """, (status, instance["phase"], json.dumps(game.data["monsters"]), instance["id"]))


def synchronize(database, character_id, game):
    instance = game.data["instance"]
    if not instance or "party_id" not in instance:
        return False
    shared = database.execute("""
        SELECT i.status, i.phase, i.deadline, i.monsters
        FROM party_instances AS i JOIN party_members AS m ON m.party_id = i.party_id
        WHERE i.id = ? AND m.character_id = ?
    """, (instance["id"], character_id)).fetchone()
    if shared is None:
        game.return_from_instance("abandoned")
        return True

    if shared["status"] == "active" and shared["deadline"] <= game.now:
        database.execute("UPDATE party_instances SET status = 'timeout' WHERE id = ?", (instance["id"],))
    if shared["status"] == "timeout":
        instance["deadline"] = min(instance["deadline"], game.now)
        return False

    monsters = json.loads(shared["monsters"])
    changed = (monsters != game.data["monsters"] or shared["phase"] != instance["phase"])
    game.data["monsters"] = monsters
    instance["phase"] = shared["phase"]
    if shared["status"] == "cleared" and instance["status"] == "active":
        game.finish_instance("cleared")
        if game.data["health"] > 0:
            game.record("finish", game.data["scene"])
        return True
    return changed
