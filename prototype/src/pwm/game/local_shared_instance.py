"""Keep a group's dungeon state in one durable instance."""

import json
import secrets
from sqlite3 import IntegrityError

from pwm.game.local_party import members, party_for
from pwm.game.local_rules import require


def initialize(database):
    """Create the shared instance and loot tables.

    Args:
        database: SQLite connection used to initialize the local world.
    """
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
        CREATE TABLE IF NOT EXISTS party_loot (
            id TEXT PRIMARY KEY NOT NULL,
            instance_id TEXT NOT NULL REFERENCES party_instances (id) ON DELETE CASCADE,
            item TEXT NOT NULL,
            x INTEGER NOT NULL,
            z INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS loot_by_instance ON party_loot (instance_id);
    """)


def enter(database, character_id, game, portal):
    """Open or join a group instance through the requested portal.

    The instance must be saved before the caller can save the character's
    position and record a successful entry. Apply the destination's minimum
    party size when opening and its maximum for every admission. A destination
    can count only members in the leader's source scene toward its minimum.
    A configured level floor applies to the character requesting entry.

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
    source_scene = game.data["scene"]
    database.execute(
        """
        UPDATE party_instances SET status = 'timeout'
        WHERE party_id = ? AND status = 'active' AND deadline <= ?
    """,
        (party_id, game.now),
    )
    active = database.execute(
        """
        SELECT id, scene, deadline, status, phase, monsters FROM party_instances
        WHERE party_id = ? AND status = 'active'
    """,
        (party_id,),
    ).fetchone()
    require(active is not None or party["leader_id"] == character_id, "leader_required")
    game.apply("travel", portal, None)
    instance = game.data["instance"]
    require(instance is not None, "not_instance_portal")
    require(party["match_destination"] in (None, game.data["scene"]), "match_destination_required")
    require(active is None or active["scene"] == game.data["scene"], "party_instance_already_active")
    min_level = game.scene.get("party_min_level")
    require(min_level is None or game.level >= min_level, "party_level_required")
    minimum = game.scene.get("party_min_members") if active is None else None
    maximum = game.scene.get("party_max_members")
    if minimum is not None or maximum is not None:
        size = len(members(database, party_id))
        if minimum is not None:
            eligible = size
            if game.scene.get("party_entry_same_scene") is True:
                (eligible,) = database.execute(
                    """
                    SELECT COUNT(*)
                    FROM party_members JOIN campaign_state USING (character_id)
                    WHERE party_id = ? AND json_extract(state, '$.scene') = ?
                        AND json_extract(state, '$.instance') IS NULL
                """,
                    (party_id, source_scene),
                ).fetchone()
            require(eligible >= minimum, "party_too_small")
        require(maximum is None or size <= maximum, "party_too_large")
    instance["party_id"] = party_id
    game.data["party_instance_entry_id"] = instance["id"]
    if active is not None:
        for field in ("id", "deadline", "phase"):
            instance[field] = active[field]
        game.data["monsters"] = read_combat(database, game, active)
        return
    saved = database.execute(
        """
        INSERT INTO party_instances (id, party_id, scene, deadline, status, phase, monsters)
        VALUES (?, ?, ?, ?, 'active', ?, ?)
    """,
        (
            instance["id"],
            party_id,
            game.data["scene"],
            instance["deadline"],
            instance["phase"],
            json.dumps(game.data["monsters"]),
        ),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save the party instance")


def save_combat(database, game, phase, status, monsters):
    """Store shared health and any pending respawn deadlines together.

    Args:
        database: SQLite connection in the caller's write transaction.
        game: Campaign holding the shared instance and its pending deadlines.
        phase: Current combat phase for the whole instance.
        status: Current shared instance status.
        monsters: Current health of each target in this instance.

    Raises:
        IntegrityError: The shared combat state was not saved.
    """
    combat = {"health": monsters, "respawns": game.shared_respawns} if game.shared_respawns else monsters
    saved = database.execute(
        """
        UPDATE party_instances SET status = ?, phase = ?, monsters = ? WHERE id = ?
    """,
        (status, phase, json.dumps(combat), game.data["instance"]["id"]),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save shared combat state")


def read_combat(database, game, shared):
    """Read shared health and restore any due targets in the active phase.

    Older shared instances stored only a flat target-to-health mapping.

    Args:
        database: SQLite connection in the caller's write transaction.
        game: Campaign receiving the common combat state.
        shared: Saved SQLite row for the shared instance.

    Returns:
        Current health of each target in the shared instance.

    Raises:
        IntegrityError: A due respawn could not be stored in the shared state.
    """
    combat = json.loads(shared["monsters"])
    respawns = combat.get("respawns")
    if isinstance(respawns, dict):
        monsters = combat["health"]
        game.shared_respawns = respawns
    else:
        monsters = combat
        game.shared_respawns = {}
    if shared["status"] != "active":
        return monsters

    ready = [target for target, deadline in game.shared_respawns.items() if game.now >= deadline]
    definitions = game.scene.get("monsters", {})
    for target in ready:
        monster = definitions.get(target)
        if monster and monster.get("phase") == shared["phase"]:
            monsters[target] = monster["health"]
        del game.shared_respawns[target]
    if ready:
        save_combat(database, game, shared["phase"], "active", monsters)
    return monsters


def publish_combat(database, game, target):
    """Publish a successful attack and create any configured drop on defeat.

    Args:
        database: SQLite connection in the caller's write transaction.
        game: Campaign of the participant who attacked.
        target: Target identifier of the completed attack.

    Raises:
        IntegrityError: The shared combat result or drop could not be saved.
    """
    instance = game.data["instance"]
    if instance and "party_id" in instance:
        status = "cleared" if instance["status"] == "cleared" else "active"
        monsters = game.data["monsters"]
        defeated = not monsters[target]
        monster = game.scene["monsters"][target]
        if status == "cleared":
            game.shared_respawns.clear()
        elif defeated and (delay := monster.get("respawn_seconds")) is not None:
            game.shared_respawns[target] = game.now + delay
        save_combat(database, game, instance["phase"], status, monsters)
        if defeated and (item := monster.get("party_loot")) is not None:
            x, z = monster["at"]
            inserted = database.execute(
                """
                INSERT INTO party_loot (id, instance_id, item, x, z) VALUES (?, ?, ?, ?, ?)
            """,
                (secrets.token_hex(8), instance["id"], item, x, z),
            )
            if inserted.rowcount != 1:
                raise IntegrityError("Could not save the party loot")


def loot_view(database, game):
    """List unclaimed drops visible to the living member of a current party instance.

    The caller refreshes membership and instance state before reading.

    Args:
        database: SQLite connection in the caller's transaction.
        game: Refreshed campaign for the role viewing the scene.

    Returns:
        Drop IDs, item IDs, and world positions for the current instance.
    """
    instance = game.data["instance"]
    if not instance or "party_id" not in instance or game.now >= instance["deadline"] or not game.data["health"]:
        return []
    rows = database.execute(
        """
        SELECT id, item, x, z FROM party_loot WHERE instance_id = ? ORDER BY id
    """,
        (instance["id"],),
    )
    return [{"id": row["id"], "item": row["item"], "position": [row["x"], 0, row["z"]]} for row in rows]


def pick_loot(database, game, drop_id):
    """Move one unclaimed party drop into the selected member's bag.

    Args:
        database: SQLite connection in the caller's immediate transaction.
        game: Refreshed campaign for the role picking up the item.
        drop_id: Identifier published by the server for this drop.

    Raises:
        local_rules.RuleError: The drop is unavailable or out of reach.
        IntegrityError: The drop was not removed from the instance.
    """
    drop = next((entry for entry in loot_view(database, game) if entry["id"] == drop_id), None)
    require(drop is not None, "party_loot_not_found", 404)
    x, _, z = drop["position"]
    game.reach((x, z), 1, "party_loot_out_of_range")
    if database.execute("DELETE FROM party_loot WHERE id = ?", (drop_id,)).rowcount != 1:
        raise IntegrityError("Could not remove the party loot")
    game.change_item(drop["item"], 1)


def synchronize(database, character_id, game):
    """Refresh a participant from the common phase, health and outcome.

    Args:
        database: SQLite connection in the caller's write transaction.
        character_id: Party member refreshing the campaign.
        game: Campaign state loaded for the selected character.

    Returns:
        Whether the role's campaign state needs to be saved.
    """
    instance = game.data["instance"]
    if not instance or "party_id" not in instance:
        return False
    shared = database.execute(
        """
        SELECT i.status, i.phase, i.deadline, i.monsters
        FROM party_instances AS i JOIN party_members AS m ON m.party_id = i.party_id
        WHERE i.id = ? AND m.character_id = ?
    """,
        (instance["id"], character_id),
    ).fetchone()
    if shared is None:
        game.return_from_instance("abandoned")
        return True

    expired = shared["status"] == "active" and shared["deadline"] <= game.now
    if expired:
        database.execute("UPDATE party_instances SET status = 'timeout' WHERE id = ?", (instance["id"],))
    if expired or shared["status"] == "timeout":
        instance["deadline"] = min(instance["deadline"], game.now)
        return False

    monsters = read_combat(database, game, shared)
    changed = monsters != game.data["monsters"] or shared["phase"] != instance["phase"]
    game.data["monsters"] = monsters
    instance["phase"] = shared["phase"]
    if shared["status"] == "cleared" and instance["status"] == "active":
        game.finish_instance("cleared")
        if game.data["health"] > 0:
            game.record("finish", game.data["scene"])
        return True
    return changed
