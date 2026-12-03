"""Model and persist a standalone single-player campaign."""

import json
from pathlib import Path
import re
import secrets

from local_rules import RuleError, require
import local_shared_instance as shared_instance


CONTENT = json.loads(Path(__file__).with_name("lab_campaign.json").read_text(encoding="utf-8"))
REVISION = CONTENT["revision"]
GUIDE_ID = "lab-guide"
INTRO_QUEST_ID = "lab-meet-guide"
ENTRY_SCENE = "lab-entry"
INSTANCES = CONTENT["instances"]
BASE_HEALTH = 12
MAX_ENERGY = 6
ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")


def distance(left, right):
    return abs(left[0] - right[0]) + abs(left[1] - right[1])


def world_position(position):
    return [position[0], 0, position[1]]


def require_position(scene, position, entry_limit=None):
    x, z = position
    width, length = scene["size"]
    if entry_limit is not None:
        width = min(width, entry_limit + 1)
    require(0 <= x < width and 0 <= z < length and position not in scene["walls"], "blocked_position")


class Campaign:
    def __init__(self, now, data=None, guided=False):
        self.now = now
        self.guided = guided
        if data is not None:
            self.data = data
            return
        self.data = {
            "health": BASE_HEALTH, "energy": MAX_ENERGY, "xp": 0, "coins": 5,
            "items": {"tonic": 1}, "equipment": None, "cooldowns": {}, "quests": {},
            "instance": None, "last_instance": None,
        }
        self.arrive(ENTRY_SCENE, [0, 0])

    @property
    def scene(self):
        return CONTENT["scenes"][self.data["scene"]]

    @property
    def level(self):
        return 1 + self.data["xp"] // 10

    @property
    def max_health(self):
        return BASE_HEALTH + 2 * (self.level - 1)

    @property
    def state_version(self):
        return self.data.get("state_version", 0)

    def arrive(self, scene, position):
        self.data["scene"] = scene
        self.data["position"] = position
        self.data["gathered"] = []
        self.data["monsters"] = {
            name: monster["health"] for name, monster in self.scene.get("monsters", {}).items()
        }

    def quest_status(self, quest_id):
        if quest_id == INTRO_QUEST_ID:
            return "complete" if self.guided else None
        return self.data["quests"].get(quest_id, {}).get("status")

    def accept(self, target):
        quest = self.quest_at_npc(target)
        require(self.quest_status(target) is None, "quest_already_taken")
        require(all(self.quest_status(dependency) == "complete" for dependency in quest["requires"]),
                "prerequisite_missing")
        self.data["quests"][target] = {"status": "active", "progress": [0] * len(quest["goals"])}

    def quest_at_npc(self, target):
        quest = CONTENT["quests"].get(target)
        require(quest is not None, "quest_not_found", 404)
        self.reach_npc(quest["npc"])
        return quest

    def record(self, event, target):
        for quest_id, state in self.data["quests"].items():
            if state["status"] != "active":
                continue
            for index, (goal_event, goal_target, count) in enumerate(CONTENT["quests"][quest_id]["goals"]):
                if (goal_event, goal_target) == (event, target):
                    state["progress"][index] = min(count, state["progress"][index] + 1)

    def turn_in(self, target):
        quest = self.quest_at_npc(target)
        require(self.quest_status(target) == "active", "quest_not_active")
        progress = self.data["quests"][target]["progress"]
        require(all(done >= goal[2] for done, goal in zip(progress, quest["goals"])), "quest_incomplete")
        delivery = quest.get("delivery", {})
        require(all(self.data["items"].get(item, 0) >= amount for item, amount in delivery.items()),
                "delivery_items_missing")
        reward = quest["reward"]
        for item, amount in delivery.items():
            self.change_item(item, -amount)
        self.data["quests"][target]["status"] = "complete"
        self.data["xp"] += reward["xp"]
        self.data["coins"] += reward["coins"]
        for item, amount in reward["items"].items():
            self.change_item(item, amount)

    def reach(self, position, radius, error):
        require(distance(self.data["position"], position) <= radius, error)

    def reach_npc(self, target):
        position = self.scene.get("npcs", {}).get(target)
        require(position is not None, "npc_not_found", 404)
        self.reach(position, 2, "npc_out_of_range")

    def talk(self, target):
        self.reach_npc(target)
        if target == GUIDE_ID:
            self.guided = True
        self.record("talk", target)

    def entry_limit(self):
        limit = self.scene["size"][0] - 1
        instance = self.data["instance"]
        if instance and instance["phase"] == "entry":
            return min(limit, INSTANCES[self.data["scene"]].get("entry_limit", limit))
        return limit

    def move(self, target):
        x, _, z = target
        position = [x, z]
        require_position(self.scene, position, self.entry_limit())
        self.reach(position, 1, "step_too_far")
        self.data["position"] = position

    def travel(self, target):
        portal = self.scene["portals"].get(target)
        require(portal is not None, "portal_not_found", 404)
        self.reach(portal["at"], 1, "portal_out_of_range")
        require("quest" not in portal or self.quest_status(portal["quest"]) in {"active", "complete"},
                "portal_locked")
        if portal.get("return_to_entry"):
            require(self.data["instance"] is not None, "not_in_instance")
            self.return_from_instance("abandoned")
            return

        destination = portal["scene"]
        position = portal["arrival"]
        if destination == self.data["scene"]:
            require_position(self.scene, position, self.entry_limit())
            self.data["position"] = position
            return

        require(self.data["instance"] is None, "use_instance_exit")
        rules = INSTANCES.get(destination)
        limit = rules.get("entry_limit") if rules and "sentinel" in rules else None
        require_position(CONTENT["scenes"][destination], position, limit)
        if rules:
            self.data["instance"] = {
                "id": secrets.token_hex(8),
                "phase": "entry" if "sentinel" in rules else "warden",
                "status": "active",
                "deadline": self.now + rules["seconds"],
                "return_to": {"scene": self.data["scene"], "position": portal["at"]},
            }
        self.arrive(destination, position)
        self.record("visit", destination)

    def finish_instance(self, status):
        instance = self.data["instance"]
        if instance["status"] == "active":
            instance["status"] = status
            self.data["last_instance"] = {"id": instance["id"], "status": status}

    def leave_instance(self, status):
        self.finish_instance(status)
        self.data["instance"] = None

    def instance_return_point(self):
        instance = self.data["instance"]
        if "return_to" in instance:
            return instance["return_to"]
        return INSTANCES[self.data["scene"]]["legacy_return"]

    def return_from_instance(self, status):
        point = self.instance_return_point()
        destination, position = point["scene"], point["position"]
        require_position(CONTENT["scenes"][destination], position)
        self.leave_instance(status)
        self.arrive(destination, position)
        self.record("visit", destination)

    def expire(self):
        instance = self.data["instance"]
        if instance and instance["status"] == "active" and self.now >= instance["deadline"]:
            self.return_from_instance("timeout")
            return True
        return False

    def change_item(self, item, amount):
        items = self.data["items"]
        count = items.get(item, 0) + amount
        if count:
            items[item] = count
        else:
            items.pop(item, None)

    def gather(self, target):
        node = self.scene.get("nodes", {}).get(target)
        require(node is not None, "node_not_found", 404)
        self.reach(node["at"], 1, "node_out_of_range")
        require(target not in self.data["gathered"], "node_depleted")
        self.data["gathered"].append(target)
        self.change_item(node["item"], 1)
        self.record("gather", target)

    def active_monsters(self):
        instance = self.data["instance"]
        phase = instance["phase"] if instance else None
        return {
            name: monster for name, monster in self.scene.get("monsters", {}).items()
            if self.data["monsters"][name] and monster.get("phase") == phase
        }

    def use_skill(self, target, skill):
        ability = CONTENT["skills"].get(skill)
        require(ability is not None, "skill_not_found", 404)
        monster = self.active_monsters().get(target)
        require(monster is not None, "monster_not_found", 404)
        self.reach(monster["at"], ability["range"], "target_out_of_range")
        require(self.now >= self.data["cooldowns"].get(skill, 0), "skill_on_cooldown")
        require(self.data["energy"] >= ability["energy"], "insufficient_energy")
        equipment = CONTENT["items"].get(self.data["equipment"], {})
        health = max(0, self.data["monsters"][target] - ability["damage"] - equipment.get("power", 0))
        self.data["energy"] -= ability["energy"]
        self.data["cooldowns"][skill] = self.now + ability["cooldown"]
        self.data["monsters"][target] = health
        if health:
            self.hit(monster["damage"])
            return
        self.defeat(target, monster)

    def defeat(self, target, monster):
        self.data["xp"] += monster["xp"]
        if "item" in monster:
            self.change_item(monster["item"], 1)
        self.record("defeat", target)
        instance = self.data["instance"]
        if instance is None:
            return
        scene = self.data["scene"]
        rules = INSTANCES[scene]
        if target == rules.get("sentinel"):
            instance["phase"] = "warden"
        elif target == rules["warden"]:
            self.finish_instance("cleared")
            self.record("finish", scene)

    def hit(self, damage):
        self.data["health"] = max(0, self.data["health"] - damage)
        if self.data["health"] == 0 and self.data["instance"]:
            self.finish_instance("defeated")

    def wait(self):
        attacker = next((monster for monster in self.active_monsters().values()
                         if distance(self.data["position"], monster["at"]) <= 1), None)
        if attacker:
            self.hit(attacker["damage"])
        else:
            self.data["energy"] = min(MAX_ENERGY, self.data["energy"] + 1)

    def respawn(self):
        require(not self.data["health"], "character_alive")
        if self.data["instance"]:
            self.leave_instance("defeated")
        self.arrive(ENTRY_SCENE, [0, 0])
        self.data["health"] = self.max_health
        self.data["energy"] = MAX_ENERGY

    def equip(self, target):
        require(self.data["items"].get(target) and "power" in CONTENT["items"][target], "item_not_equippable")
        self.data["equipment"] = target

    def use_item(self, target):
        healing = CONTENT["items"].get(target, {}).get("heal")
        require(healing and self.data["items"].get(target), "item_not_usable")
        require(self.data["health"] < self.max_health, "health_full")
        self.data["health"] = min(self.max_health, self.data["health"] + healing)
        self.change_item(target, -1)

    def buy(self, target):
        self.reach_npc("field-merchant")
        price = CONTENT["items"].get(target, {}).get("buy")
        require(price is not None, "not_for_sale", 404)
        require(self.data["coins"] >= price, "insufficient_coins")
        self.data["coins"] -= price
        self.change_item(target, 1)

    def sell(self, target):
        self.reach_npc("field-merchant")
        price = CONTENT["items"].get(target, {}).get("sell")
        require(price and self.data["items"].get(target) and target != self.data["equipment"], "item_not_sellable")
        self.change_item(target, -1)
        self.data["coins"] += price

    def apply(self, action, target, skill):
        if action == "respawn":
            self.respawn()
            return
        require(self.data["health"] > 0, "character_defeated")
        if action == "use_skill":
            self.use_skill(target, skill)
        elif action == "wait":
            self.wait()
        else:
            getattr(self, action)(target)

    def instance_view(self):
        instance = self.data["instance"]
        if instance is None:
            return None
        point = self.instance_return_point()
        return {
            **instance,
            "return_to": {"scene": point["scene"], "position": world_position(point["position"])},
            "remaining": max(0, instance["deadline"] - self.now),
        }

    def view(self):
        scene = self.scene
        return {
            **{name: self.data[name] for name in (
                "scene", "health", "energy", "coins", "xp", "items", "equipment", "quests", "last_instance",
            )},
            "state_version": self.state_version,
            "position": world_position(self.data["position"]),
            "level": self.level,
            "max_health": self.max_health,
            "bounds": {"size": scene["size"], "entry_limit_x": self.entry_limit(), "walls": scene["walls"]},
            "npcs": [{"id": name, "position": world_position(at)} for name, at in scene.get("npcs", {}).items()],
            "monsters": [
                {"id": name, "position": world_position(monster["at"]), "health": self.data["monsters"][name]}
                for name, monster in self.active_monsters().items()
            ],
            "nodes": [
                {"id": name, "position": world_position(node["at"]), "available": name not in self.data["gathered"]}
                for name, node in scene.get("nodes", {}).items()
            ],
            "portals": [
                {"id": name, "position": world_position(portal["at"])} for name, portal in scene["portals"].items()
            ],
            "instance": self.instance_view(),
        }


TARGET_ACTIONS = {
    "move", "talk", "accept", "turn_in", "travel", "party_travel", "gather", "use_skill",
    "equip", "use_item", "buy", "sell",
}
NO_TARGET_ACTIONS = {"wait", "respawn"}


def parse_command(body):
    action, target, skill = body.get("action"), body.get("target"), body.get("skill")
    key = body.get("request_id")
    expected_version = body.get("state_version")
    require(isinstance(key, str) and ID_PATTERN.fullmatch(key), "invalid_request_id", 400)
    if "state_version" in body:
        require(type(expected_version) is int and 0 <= expected_version < 2**63, "invalid_state_version", 400)
    require(isinstance(action, str) and action in TARGET_ACTIONS | NO_TARGET_ACTIONS, "unknown_action", 400)
    if action == "move":
        require(isinstance(target, list) and len(target) == 3 and all(type(value) is int for value in target)
                and target[1] == 0, "invalid_position", 400)
    elif action in TARGET_ACTIONS:
        require(isinstance(target, str) and ID_PATTERN.fullmatch(target), "invalid_target", 400)
    else:
        require(target is None, "unexpected_target", 400)
    if action == "use_skill":
        require(isinstance(skill, str) and ID_PATTERN.fullmatch(skill), "invalid_skill", 400)
    else:
        require(skill is None, "unexpected_skill", 400)
    return key, action, target, skill, expected_version


def initialize(database):
    database.executescript("""
        CREATE TABLE IF NOT EXISTS campaign_state (
            character_id INTEGER PRIMARY KEY REFERENCES characters (id),
            state TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS campaign_requests (
            character_id INTEGER NOT NULL REFERENCES characters (id),
            request_id TEXT NOT NULL,
            command TEXT NOT NULL,
            response TEXT NOT NULL,
            PRIMARY KEY (character_id, request_id)
        );
    """)


def load(database, character_id, now):
    row = database.execute("SELECT state FROM campaign_state WHERE character_id = ?", (character_id,)).fetchone()
    guided = database.execute("SELECT 1 FROM met_guide WHERE character_id = ?", (character_id,)).fetchone()
    return Campaign(now, json.loads(row["state"]) if row else None, bool(guided))


def save(database, character_id, campaign):
    campaign.data["state_version"] = campaign.state_version + 1
    database.execute("""
        INSERT INTO campaign_state (character_id, state) VALUES (?, ?)
        ON CONFLICT (character_id) DO UPDATE SET state = excluded.state
    """, (character_id, json.dumps(campaign.data)))
    if campaign.guided:
        database.execute("INSERT OR IGNORE INTO met_guide (character_id) VALUES (?)", (character_id,))


def refresh(database, character_id, now):
    game = load(database, character_id, now)
    changed = shared_instance.synchronize(database, character_id, game)
    if game.expire() or changed:
        save(database, character_id, game)
    return game


def process(database, character_id, now, body):
    key, action, target, skill, expected_version = parse_command(body)
    command = [action, target, skill]
    if expected_version is not None:
        command.append(expected_version)
    command = json.dumps(command)
    receipt = database.execute("""
        SELECT command, response FROM campaign_requests WHERE character_id = ? AND request_id = ?
    """, (character_id, key)).fetchone()
    if receipt is not None:
        require(receipt["command"] == command, "request_id_reused")

    campaign = load(database, character_id, now)
    changed = shared_instance.synchronize(database, character_id, campaign)
    expired = campaign.expire()
    if receipt is not None:
        if changed or expired:
            save(database, character_id, campaign)
        return json.loads(receipt["response"])
    if expired:
        event = "instance_timeout"
    else:
        current_version = campaign.state_version + int(changed)
        require(expected_version is None or expected_version == current_version, "stale_world_state")
        if action == "party_travel":
            shared_instance.enter(database, character_id, campaign, target)
        else:
            campaign.apply(action, target, skill)
            if action == "use_skill":
                shared_instance.publish_combat(database, campaign)
        event = action
    save(database, character_id, campaign)
    response = {"event": event, "campaign": campaign.view()}
    database.execute("""
        INSERT INTO campaign_requests (character_id, request_id, command, response) VALUES (?, ?, ?, ?)
    """, (character_id, key, command, json.dumps(response)))
    return response
