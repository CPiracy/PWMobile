"""Verify authored item sources, prerequisites and nominal payouts."""

import tomllib
from pathlib import Path
from types import SimpleNamespace

import attach_quest_item_operations as author
import pytest

from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import parse_mission, parse_missions

PACK = Path(__file__).resolve().parents[2] / "config/acceptance/quest-item-operation-pack.toml"
TOKENS = (70011, 70012, 70013, 70014, 70015, 70016, 70017, 70018, 70019, 70030)


@pytest.mark.parametrize("root", (7001, 7101, 7201, 7301))
def test_barter_chain_preserves_payment_and_prerequisite_order(monkeypatch, root):
    """Verify all nine stages bind the next receipt to the previous payment.

    Args:
        monkeypatch: Fixture replacing the mounted terrain query.
        root: First quest of the authored barter variant.
    """
    policy = tomllib.loads(PACK.read_text(encoding="utf-8"))
    scene_class = policy["contact"]["scene_class"]
    point = (1, 3, 5)
    npc = SceneNpc(policy["contact"]["server_id"], 5657, point, 1, 1)
    scene = SimpleNamespace(
        npcs=(npc,), spawn=point, class_id=scene_class, require_ground_contact=True, supports_public_return=True
    )
    monkeypatch.setattr(author, "contact_point", lambda *args: point)
    orders = {key: policy[key] for key in ("contact", "barter")} | {"mission_count": 36}
    built, _, _ = author.build_item_quests(orders, {scene_class: scene})
    missions = parse_missions(built)
    assert set(missions) == {first + step for first in (7001, 7101, 7201, 7301) for step in range(9)}
    for step, (payment, receipt) in enumerate(zip(TOKENS[:-1], TOKENS[1:], strict=True)):
        quest = missions[root + step]
        assert quest.prerequisites == ((root + step - 1,) if step else ())
        assert quest.npc == quest.turn_in_npc
        assert (quest.experience, quest.silver, quest.can_abandon) == (4, 6, False)
        operation = quest.item_operation
        assert (operation.kind, operation.source_id, operation.item_id, operation.count) == (
            "exchange",
            5657,
            receipt,
            1,
        )
        assert (operation.payment.item_id, operation.payment.quantity) == (payment, 1)
        assert operation.entry_fee_silver == (None if step else 1)


def test_gather_chain_counts_operations_from_the_selected_node(monkeypatch):
    """Keep accepted gather attempts separate from item stack quantities.

    Args:
        monkeypatch: Fixture replacing the mounted terrain query.
    """
    policy = tomllib.loads(PACK.read_text(encoding="utf-8"))["gather"]
    point = (1, 3, 5)
    npc = SceneNpc(policy["contact"], 5834, point, 1, 1)
    scene = SimpleNamespace(
        npcs=(npc,), spawn=point, class_id=91, require_ground_contact=True, supports_public_return=True
    )
    monkeypatch.setattr(author, "contact_point", lambda *args: point)
    monkeypatch.setattr(author, "route_to", lambda *args, **kwargs: [point])
    built = author.build_gather_quests(policy, {91: scene}, 0.8)
    missions = list(parse_missions(built).values())
    assert [quest.mission_id for quest in missions] == [5243, 5244, 5245]
    assert [quest.prerequisites for quest in missions] == [(), (5243,), (5244,)]
    assert [quest.item_operation.count for quest in missions] == [10, 30, 50]
    for quest in missions:
        operation = quest.item_operation
        assert quest.npc == quest.turn_in_npc
        assert (operation.kind, operation.source_id, operation.item_id) == ("gather", 46, 7105)
        assert (operation.scene_class, operation.count_by) == (91, "operations")


def test_pickup_and_delivery_preserve_external_prerequisites(monkeypatch):
    """Resolve the remaining authored package into distinct contacts and real drops."""
    policy = tomllib.loads(PACK.read_text(encoding="utf-8"))
    station = policy["contact"]
    point = (1, 3, 5)
    giver = SceneNpc(station["server_id"], 5657, point, 1, 1)
    recipient = SceneNpc(2006387, 6387, (2, 3, 5), 1, 1)
    scene = SimpleNamespace(
        npcs=(giver, recipient),
        spawn=point,
        class_id=station["scene_class"],
        require_ground_contact=True,
        supports_public_return=True,
        ground=SimpleNamespace(resolve_entry=lambda position, **kwargs: position),
        ground_profile=None,
        accepts_saved_position=lambda position, profile: True,
    )
    monkeypatch.setattr(author, "contact_point", lambda scene, origin, npc, radius: npc.position)
    monkeypatch.setattr(author, "route_to", lambda scene, origin, area, **kwargs: [area.position])
    subset = {key: policy[key] for key in ("contact", "barter", "deliveries", "pickups")}
    subset["barter"] = subset["barter"] | {"chains": []}
    rows, actors, targets = author.build_item_quests(subset | {"mission_count": 4}, {scene.class_id: scene})
    missions = {row["mission_id"]: parse_mission(row, None) for row in rows}

    delivery = missions[2452]
    assert delivery.prerequisites == (2451,)
    assert delivery.npc.data_id == giver.data_id and delivery.turn_in_npc.data_id == recipient.data_id
    assert delivery.item_operation.issue_at_accept and delivery.item_operation.item_id == 6200

    pickups = {1802: (1801, 2691, 1028, 1), 5087: (5086, 6170, 1055, 10), 7708: (7707, 6302, 1084, 5)}
    for mid, (predecessor, creature, item, count) in pickups.items():
        quest = missions[mid]
        operation = quest.item_operation
        assert quest.prerequisites == (predecessor,)
        assert (operation.kind, operation.source_id, operation.item_id, operation.count) == (
            "pickup",
            creature,
            item,
            count,
        )
        [actor] = [actor for actor in actors[scene.class_id] if actor.data_id == creature]
        [target] = [target for target in targets if target["server_id"] == actor.server_id]
        assert target["victory_drop"] == {"item_id": item, "quantity": 1}
