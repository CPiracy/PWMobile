"""Validate complete mounted NPC exchange routes and independent variants."""

import csv

import pytest

from pwm.config.mission_trades import read_trade_sources


def write_rows(path, rows):
    """Write one synthetic mounted table."""
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def change_field(root, table, column, value, *, key, locale="*"):
    """Change one numeric identity or condition in the selected locales."""
    for path in root.glob(f"UpdateResPackage/ResData/{locale}/Table/{table}_JD.txt"):
        with path.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream, delimiter="\t"))
        next(row for row in rows if row["Id"] == str(key))[column] = value
        write_rows(path, rows)


@pytest.fixture
def trade_catalog(tmp_path):
    """Build two equivalent three-step circular handoffs with an intermap leg."""
    participants = ((6, 51, (20, 10, 30)), (6, 52, (80, 10, 30)), (11, 53, (20, 20, 30)))
    bases, dictionaries, lines = [], [], []
    for base_id in (101, 201):
        for index, (giver, recipient) in enumerate(zip(participants, participants[1:] + participants[:1], strict=True)):
            key = base_id + index
            bases.append(
                {
                    "Id": key,
                    "IsClientMis": 0,
                    "MisType": 9,
                    "SubMisType": 2,
                    "LogicType": 3,
                    "LogicID0": 301 + index,
                    "LogicID1": -1,
                    "LogicID2": -1,
                    "LimitID": key,
                    "BonusID": -1,
                    "NextMisID0": key + 1 if index < 2 else -1,
                    "NextMisID1": -1,
                    "StatisticsID": 900,
                    "ScriptID": -1,
                    "EventTriggerID": -1,
                    "IsCanAskHelp": 0,
                    "IsFriendMis": 0,
                    "IsCanAbandon": 0,
                    "AutoAccept": 1,
                    "AutoAcceptTrigerType": 1,
                    "AutoComit": 0,
                    "RealMisId": -1,
                    "ChapterID": -1,
                    "MisGuideId": -1,
                    "MissionTrackType": -1,
                    "AddSpeedBuff": 0,
                    "AutoSendMailWriterName": "",
                    "AutoSendMailContent": "",
                    **{f"MisStateNeedMove{n}": -1 for n in range(1, 5)},
                }
            )
            dictionary = {
                "Id": key,
                "AceptDesc": key * 10 + 1,
                "ComitDesc": key * 10 + 2,
                "OptDesc": 9999,
                "ProgressText0": "0/1",
                "MainUIDec": "Return an item to the next merchant",
                "TraceText0": "Exchange the item",
                "TraceText1": "",
                "TraceText2": "",
                "ProgressText1": "",
                "ProgressText2": "",
                "UsableItemID": -1,
                "UnhideNpcDataID": -1,
                "TipsId": -1,
                "AceptSoundID": -1,
                "ComitSoundID": -1,
                "OptSoundID": -1,
                "IsAutoSearch": 1,
                "AutoBattleAfterSearch": 1,
                "SkipAcceptUI": 0,
                "SkipComitUI": 0,
                "InUnAceptList": 0,
                "SearchMove": 0,
                "IsAutoPickUp": 0,
                "PrepareAutoPickupTime": 0,
                "ShowPermanentEffect": 0,
                "AceptIsFly": 0,
                "ComitIsFly": 0,
            }
            for prefix, (scene, npc, position) in (("Acept", giver), ("Comit", recipient)):
                dictionary.update({prefix + "NpcSceneID": scene, prefix + "NpcDataID": npc})
                dictionary.update(
                    {prefix + "Pos" + axis: coordinate for axis, coordinate in zip("XYZ", position, strict=True)}
                )
            for n in range(3):
                dictionary.update({f"TarNpcSceneID{n}": -1, f"TarNpcDataID{n}": -1, f"TarPosIsFly{n}": 0})
                dictionary.update({f"TarPos{axis}{n}": -1 for axis in "XYZ"})
            dictionaries.append(dictionary)
            for label, actor in (("AceptDesc", giver[1]), ("ComitDesc", recipient[1])):
                group = dictionary[label]
                lines.append(
                    {
                        "Id": group * 10,
                        "GroupID": group,
                        "CameraType": 1,
                        "SpeakerType": 0,
                        "SpeakerID": actor,
                        "Content": "A trade offer",
                        "LifeTime": 3,
                        "SoundID": -1,
                        "EffectID": -1,
                        "AnimID": -1,
                        "IsBlank": 0,
                    }
                )
    lines.append(lines[0] | {"Id": 99990, "GroupID": 9999, "SpeakerType": 1, "SpeakerID": -1})
    actors = [
        {
            "Id": npc,
            "DialogID": npc + 100,
            "DialogRadius": 2,
            "NpcType": 0,
            "ForceId": 1,
            "CombatNPC": 0,
            "IsBoss": 0,
            "ScriptID": -1,
            "SkillstrategyIndex": -1,
            "MissionNpcFlag": 0,
        }
        for _, npc, _ in participants
    ]
    npcdialog = []
    for _, npc, _ in participants:
        ids = [row["Id"] for row in dictionaries if npc in (row["AceptNpcDataID"], row["ComitNpcDataID"])]
        npcdialog.append({"Id": npc + 100, **{f"MisID{i + 1}": ids[i] if i < len(ids) else -1 for i in range(100)}})
    for locale in ("EN", "ES"):
        directory = tmp_path / "UpdateResPackage/ResData" / locale / "Table"
        directory.mkdir(parents=True)
        for table, rows in (
            ("MisBase", bases),
            ("MisDictionary", dictionaries),
            ("MisDialog", lines),
            ("NpcAttr", actors),
            ("NpcDialog", npcdialog),
        ):
            write_rows(directory / (table + "_JD.txt"), rows)
    return tmp_path


def test_discovers_both_complete_equivalent_routes_from_one_seed(trade_catalog):
    """Keep the route order, exact contact and single staged author receipt."""
    result = read_trade_sources(trade_catalog, {102})
    assert set(result) == {101, 201}
    first = result[101]
    assert first["reason"] is None
    assert first["equivalent_roots"] == [101, 201]
    assert first["statistics_id"] == 900
    assert first["activity"] is None
    assert first["source_price"] is None
    steps = first["steps"]
    assert [row["mission_id"] for row in steps] == [101, 102, 103]
    assert [row["logic_id"] for row in steps] == [301, 302, 303]
    assert [row["next_mission_id"] for row in steps] == [102, 103, None]
    assert [row["predecessor_mission_id"] for row in steps] == [None, 101, 102]
    assert steps[1]["giver"] == steps[0]["recipient"]
    assert steps[1]["recipient"] == {"scene_id": 11, "npc_id": 53, "position": [20.0, 20.0, 30.0], "radius": 2.0}
    assert steps[0]["receipt_input"] == 0
    assert steps[0]["receipt_output"] == 1
    assert steps[-1]["receipt_output"] is None
    assert steps[0]["catalog_input_candidate"] is None


@pytest.mark.parametrize(
    ("table", "column", "value", "key", "reason"),
    [
        ("MisBase", "ScriptID", 7, 102, "unsupported_action"),
        ("MisBase", "BonusID", 7, 102, "unsupported_action"),
        ("MisBase", "NextMisID1", 202, 102, "invalid_chain"),
        ("MisBase", "NextMisID0", 101, 103, "invalid_chain"),
        ("MisDictionary", "AceptPosX", 90, 102, "discontinuous_handoff"),
        ("MisDictionary", "UsableItemID", 10, 102, "unsupported_contact"),
        ("MisDictionary", "TarNpcSceneID2", 11, 102, "unsupported_contact"),
        ("MisDictionary", "ProgressText0", "0/2", 102, "unsupported_action"),
        ("MisDictionary", "TraceText1", "Another task", 102, "unsupported_action"),
        ("MisDictionary", "TraceText0", "", 102, "unsupported_action"),
        ("MisDialog", "EffectID", 20, 10220, "unverified_dialogue"),
        ("MisDialog", "SpeakerID", 51, 10220, "unverified_dialogue"),
        ("MisDialog", "Content", "", 10220, "unverified_dialogue"),
        ("NpcAttr", "ForceId", 3, 53, "unverified_dialogue"),
    ],
)
def test_malformed_step_refuses_the_whole_affected_series(trade_catalog, table, column, value, key, reason):
    """A different action, contact, graph branch, or NPC cannot be skipped."""
    change_field(trade_catalog, table, column, value, key=key)
    result = read_trade_sources(trade_catalog, {101, 201})
    assert result[101]["reason"] == reason
    assert not result[101].get("steps")


def test_localized_contact_disagreement_is_rejected(trade_catalog):
    """A translated contact cannot redirect a numeric handoff."""
    change_field(trade_catalog, "MisDictionary", "ComitPosX", 100, key=101, locale="ES")
    with pytest.raises(ValueError, match="inconsistent MisDictionary"):
        read_trade_sources(trade_catalog, {101})


def test_link_cannot_leave_its_statistics_family(trade_catalog):
    """Selecting both families must never authorize a cross-family handoff."""
    change_field(trade_catalog, "MisBase", "StatisticsID", 901, key=102)
    result = read_trade_sources(trade_catalog, {101, 102})
    assert result[101]["reason"] == "invalid_chain"
