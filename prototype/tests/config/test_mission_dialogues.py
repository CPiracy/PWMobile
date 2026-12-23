"""Require mounted proof for local conversations that carry a quest event."""

import json

import pytest
from compile_quest_balance import Goal, offer_action
from compile_quest_batches import infer_offer
from quest_batch_routes import Admissions, resolve_routes
from test_profession_starts import add_synthetic_continuation, setup_guide_deliveries
from test_profession_starts import world as world

from pwm.config.mission_catalog import (
    localized_rows,
    read_mission_contacts,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.world import game_options
from pwm.game.global_missions import parse_missions

MISSION = 261
PARENT = 831
ACTOR = 39
DIALOGUE = 294


def set_field(path, key, field, value):
    """Update a single mounted fixture field by row ID.

    Args:
        path: Synthetic locale table.
        key: Numeric row identifier.
        field: Name of the column to replace.
        value: Replacement numeric value.
    """
    header, *rows = [line.split("\t") for line in path.read_text().splitlines()]
    row = next(item for item in rows if int(item[0]) == key)
    row[header.index(field)] = str(value)
    path.write_text("\n".join("\t".join(item) for item in [header, *rows]) + "\n")


@pytest.fixture
def dialogue_world(world, tmp_path):
    """Provide one conversation and a manually selected self-event route.

    Args:
        world: Parsed synthetic two-city world.
        tmp_path: Isolated directory for the two localized sources and authored rule.

    Returns:
        Parsed world and the path to its authored rule.
    """
    rewards = setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71, 72]
    add_synthetic_continuation(tmp_path, PARENT, MISSION, 101, 501, 3, 2.5, target_npc_id=ACTOR, bonus_id=201)
    values = json.loads(rewards.read_text())
    values["201"] = {"experience": 12, "silver": 30}
    rewards.write_text(json.dumps(values))
    for base in tmp_path.rglob("MisBase_JD.txt"):
        lines = base.read_text().splitlines()
        base.write_text(lines[0] + "\tAutoAcceptTrigerType\n" + "\n".join(line + "\t1" for line in lines[1:]) + "\n")
        set_field(base, MISSION, "EventTriggerID", MISSION)
        set_field(base.with_name("MisDictionary_JD.txt"), MISSION, "TarPosX0", 0.25)
        actors = base.with_name("NpcAttr_JD.txt")
        lines = actors.read_text().splitlines()
        actors.write_text(
            lines[0]
            + "\tDialogID\n"
            + "\n".join(line + ("\t294" if line.startswith("39\t") else "\t-1") for line in lines[1:])
            + "\n"
        )
        dialogues = base.with_name("NpcDialog_JD.txt")
        columns = ["Id", *(f"MisID{i}" for i in range(1, 101))]
        row = [str(DIALOGUE), str(MISSION), *(-1 for _ in range(99))]
        dialogues.write_text("\t".join(columns) + "\n" + "\t".join(map(str, row)) + "\n")
    rule = tmp_path / "dialogue-rule.json"
    rule.write_text(
        json.dumps(
            [
                {
                    "mission_id": MISSION,
                    "limit_id": 101,
                    "logic_id": 501,
                    "event_id": MISSION,
                    "dialogue_event": True,
                    "action": {"speak": True},
                }
            ]
        )
    )
    world.game_mission_rules = rule
    return world, rule


def test_loader_keeps_verified_conversation_as_an_objective(dialogue_world):
    """Load the actual prerequisite and require dialogue before any reward.

    Args:
        dialogue_world: Verified local self-event fixture.
    """
    world, _ = dialogue_world
    mission = parse_missions(game_options(world)[1]["quest"])[MISSION]
    assert mission.prerequisites == (PARENT,)
    assert mission.speak and not mission.complete_on_accept
    assert not mission.turn_in_on_interaction
    assert mission.npc.data_id == mission.turn_in_npc.data_id == ACTOR
    assert mission.npc.area == mission.turn_in_npc.area
    assert (mission.experience, mission.silver) == (12, 30)


def test_batch_requires_explicit_dialogue_policy(dialogue_world):
    """Only the approved mounted event can become a native conversation.

    Args:
        dialogue_world: Verified local self-event fixture.
    """
    world, _ = dialogue_world
    root = world.game_profession_cdn_root
    catalog = read_mission_links(root)
    rows = read_mission_server_rows(root)
    triggers = localized_rows(root, "MisBase", {MISSION}, ("AutoAcceptTrigerType",))
    placement = read_mission_contacts(root, {MISSION})
    details = {MISSION: rows[MISSION] | placement[MISSION] | triggers[MISSION]}
    goal = Goal(ids=[MISSION], kind="speak", pay="local")
    with pytest.raises(ValueError, match="script_or_secondary_action"):
        route = resolve_routes(catalog, details, Admissions(), {PARENT}, root=root, steps=rows)[MISSION]
        infer_offer(goal, catalog[MISSION][2], details[MISSION], independent=False, conditions=route.fields)
    policy = Admissions.model_validate({"dialogue_events": [MISSION]})
    route = resolve_routes(catalog, details, policy, {PARENT}, root=root, steps=rows)[MISSION]
    assert not route.blocked and route.parents == (PARENT,)
    offer = infer_offer(goal, catalog[MISSION][2], details[MISSION], independent=False, conditions=route.fields)
    assert offer.event_id == MISSION and offer.dialogue_event
    assert offer_action(goal, offer) == {"speak": True}
    assert not offer.open_at_npc and not offer.open_at_delivery


@pytest.mark.parametrize(
    ("table", "key", "field", "value", "both"),
    [
        ("MisBase", MISSION, "EventTriggerID", 990, True),
        ("MisBase", MISSION, "ScriptID", 42, True),
        ("MisBase", MISSION, "LogicID1", 42, True),
        ("MisBase", MISSION, "AutoAcceptTrigerType", 3, True),
        ("MisBase", MISSION, "AutoAccept", 1, True),
        ("MisBase", MISSION, "AutoComit", 1, True),
        ("MisBase", PARENT, "NextMisID0", -1, True),
        ("MisDictionary", MISSION, "TarPosY0", 2.7, True),
        ("MisDictionary", MISSION, "TarNpcDataID0", 52, True),
        ("NpcDialog", DIALOGUE, "MisID1", -1, True),
        ("NpcDialog", DIALOGUE, "MisID1", -1, False),
        ("NpcAttr", ACTOR, "DialogID", -1, True),
    ],
)
def test_loader_refuses_changed_dialogue_evidence(dialogue_world, table, key, field, value, both):
    """Reject changed admission, contact or localized dialogue membership.

    Args:
        dialogue_world: Verified local self-event fixture.
        table: Mounted numeric table to change.
        key: Record to change.
        field: Field that breaks the required contract.
        value: Conflicting field value.
        both: Whether both locales carry the invalid value.
    """
    world, _ = dialogue_world
    files = sorted(world.game_profession_cdn_root.rglob(f"{table}_JD.txt"))
    for path in files if both else files[:1]:
        set_field(path, key, field, value)
    with pytest.raises(ValueError):
        game_options(world)


@pytest.mark.parametrize(
    "action",
    [{"complete_on_accept": True}, {"reach": {"point": "delivery", "radius": 0.5, "requires_interaction": False}}],
)
def test_dialogue_self_event_cannot_be_replaced_with_acceptance_or_walking(dialogue_world, action):
    """Require the conversation itself rather than an acceptance or movement shortcut.

    Args:
        dialogue_world: Verified local self-event fixture.
        action: Alternate action which must not settle this conversation.
    """
    world, rule = dialogue_world
    document = json.loads(rule.read_text())
    document[0]["action"] = action
    rule.write_text(json.dumps(document))
    with pytest.raises(ValueError):
        game_options(world)


def test_speech_self_event_requires_explicit_dialogue_rule(dialogue_world):
    """Refuse a conversation event when its explicit author approval is absent.

    Args:
        dialogue_world: Verified local self-event fixture.
    """
    world, rule = dialogue_world
    document = json.loads(rule.read_text())
    del document[0]["dialogue_event"]
    rule.write_text(json.dumps(document))
    with pytest.raises(ValueError):
        game_options(world)


def test_batch_blocks_approved_event_without_dialogue_membership(dialogue_world):
    """Keep approved but unproven events out of the generated offer set.

    Args:
        dialogue_world: Verified local self-event fixture before changing membership.
    """
    world, _ = dialogue_world
    root = world.game_profession_cdn_root
    for path in root.rglob("NpcDialog_JD.txt"):
        set_field(path, DIALOGUE, "MisID1", -1)
    catalog = read_mission_links(root)
    rows = read_mission_server_rows(root)
    triggers = localized_rows(root, "MisBase", {MISSION}, ("AutoAcceptTrigerType",))
    placement = read_mission_contacts(root, {MISSION})
    details = {MISSION: rows[MISSION] | placement[MISSION] | triggers[MISSION]}
    policy = Admissions(dialogue_events=[MISSION])
    route = resolve_routes(catalog, details, policy, {PARENT}, root=root, steps=rows)[MISSION]
    assert route.blocked == "dialogue_condition"
    assert not route.fields.get("event_id") and not route.fields.get("dialogue_event")


def test_loader_refuses_missing_dialogue_locale(dialogue_world):
    """Reject missing dialogue evidence in any locale of the mounted catalog.

    Args:
        dialogue_world: Verified local self-event fixture before a table is removed.
    """
    world, _ = dialogue_world
    next(world.game_profession_cdn_root.rglob("NpcDialog_JD.txt")).unlink()
    with pytest.raises(ValueError, match="dialogue catalog languages"):
        game_options(world)


def extend_fields(path, fields):
    """Provide explicit numeric evidence for an expanded dialogue fixture."""
    header, *rows = [line.split("\t") for line in path.read_text().splitlines()]
    columns = [field for field in fields if field not in header]
    path.write_text(
        "\n".join(
            "\t".join(item)
            for item in [header + columns, *(row + [str(fields[name]) for name in columns] for row in rows)]
        )
        + "\n"
    )


@pytest.fixture
def two_contact_dialogue(dialogue_world):
    """Add a distinct peaceful quest recipient and its localized dialogue membership."""
    world, rule = dialogue_world
    for table in world.game_profession_cdn_root.rglob("MisBase_JD.txt"):
        extend_fields(
            table,
            {
                "RealMisId": -1,
                "AddSpeedBuff": 0,
                "IsCanAskHelp": 0,
                "IsFriendMis": 0,
                "AutoSendMailWriterName": "",
                "AutoSendMailContent": "",
                **{f"MisStateNeedMove{index}": -1 for index in range(1, 5)},
            },
        )
        dictionary = table.with_name("MisDictionary_JD.txt")
        extend_fields(
            dictionary,
            {
                **{f"TarNpc{field}{index}": -1 for field in ("DataID", "SceneID") for index in (1, 2)},
                **{f"TarPos{axis}{index}": -1 for axis in "XYZ" for index in (1, 2)},
                "TarPosIsFly1": 0,
                "TarPosIsFly2": 0,
                "UsableItemID": -1,
                "UnhideNpcDataID": -1,
                "IsAutoPickUp": 0,
                "PrepareAutoPickupTime": 0,
                "IsAutoSearch": 0,
                "AutoBattleAfterSearch": 1,
                "SkipAcceptUI": 0,
                "SkipComitUI": 0,
                "SearchMove": 0,
            },
        )
        for field in ("ComitNpcDataID", "TarNpcDataID0"):
            set_field(dictionary, MISSION, field, 53)
        for field in ("ComitPosX", "TarPosX0"):
            set_field(dictionary, MISSION, field, 0.75)
        actors = table.with_name("NpcAttr_JD.txt")
        extend_fields(
            actors,
            {"NpcType": 0, "CombatNPC": 0, "IsBoss": 0, "ScriptID": -1, "SkillstrategyIndex": -1, "MissionNpcFlag": 0},
        )
        header, *rows = [line.split("\t") for line in actors.read_text().splitlines()]
        recipient = next(row.copy() for row in rows if int(row[0]) == ACTOR)
        recipient[0] = "53"
        recipient[header.index("DialogID")] = "295"
        actors.write_text("\n".join("\t".join(row) for row in [header, *rows, recipient]) + "\n")
        dialogues = table.with_name("NpcDialog_JD.txt")
        header, row = [line.split("\t") for line in dialogues.read_text().splitlines()]
        second = row.copy()
        second[0] = "295"
        dialogues.write_text("\n".join("\t".join(item) for item in [header, row, second]) + "\n")
    return world, rule


@pytest.mark.parametrize("mission_type", [2, 3])
def test_two_contact_self_event_requires_both_npc_dialogues(two_contact_dialogue, mission_type):
    """Load an exact same-map delivery from one ordinary noncombat NPC to another."""
    world, _ = two_contact_dialogue
    root = world.game_profession_cdn_root
    for path in root.rglob("MisBase_JD.txt"):
        set_field(path, MISSION, "MisType", mission_type)
    mission = parse_missions(game_options(world)[1]["quest"])[MISSION]
    assert mission.speak and mission.npc.data_id == ACTOR and mission.turn_in_npc.data_id == 53
    assert mission.prerequisites == (PARENT,)
    catalog = read_mission_links(root)
    rows = read_mission_server_rows(root)
    triggers = localized_rows(root, "MisBase", {MISSION}, ("AutoAcceptTrigerType",))
    placement = read_mission_contacts(root, {MISSION})
    details = {MISSION: rows[MISSION] | placement[MISSION] | triggers[MISSION]}
    policy = Admissions(dialogue_events=[MISSION])
    route = resolve_routes(catalog, details, policy, {PARENT}, root=root, steps=rows)[MISSION]
    assert not route.blocked
    offer = infer_offer(
        Goal(ids=[MISSION], kind="speak", pay="local"),
        catalog[MISSION][2],
        details[MISSION],
        independent=False,
        conditions=route.fields,
    )
    assert offer.dialogue_event and offer.event_id == MISSION


@pytest.mark.parametrize(
    ("table", "key", "field", "value"),
    [
        ("NpcDialog", 295, "MisID1", -1),
        ("MisBase", MISSION, "AddSpeedBuff", 1),
        ("MisBase", MISSION, "AutoSendMailContent", "mail"),
        ("MisDictionary", MISSION, "TarPosX2", 0),
        ("MisDictionary", MISSION, "UsableItemID", 5),
        ("MisDictionary", MISSION, "UnhideNpcDataID", 5),
        ("MisDictionary", MISSION, "IsAutoPickUp", 1),
        ("MisDictionary", MISSION, "IsAutoSearch", 1),
        ("NpcAttr", 53, "CombatNPC", 1),
        ("NpcAttr", 53, "MissionNpcFlag", 1),
    ],
)
def test_expanded_dialogue_refuses_additional_signals(two_contact_dialogue, table, key, field, value):
    """Positive NPC membership alone cannot erase an independent action or state requirement."""
    world, _ = two_contact_dialogue
    for path in world.game_profession_cdn_root.rglob(f"{table}_JD.txt"):
        set_field(path, key, field, value)
    with pytest.raises(ValueError):
        game_options(world)
    root = world.game_profession_cdn_root
    catalog = read_mission_links(root)
    rows = read_mission_server_rows(root)
    placement = read_mission_contacts(root, {MISSION})
    triggers = localized_rows(root, "MisBase", {MISSION}, ("AutoAcceptTrigerType",))
    details = {MISSION: rows[MISSION] | placement[MISSION] | triggers[MISSION]}
    route = resolve_routes(catalog, details, Admissions(dialogue_events=[MISSION]), {PARENT}, root=root, steps=rows)[
        MISSION
    ]
    assert route.blocked in ("dialogue_condition", "dialogue_additional_condition", "dialogue_actor_condition")
