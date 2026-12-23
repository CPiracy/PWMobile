"""Require exact mounted evidence for a reviewed quest letter dialogue."""

import csv

import pytest

from pwm.config.mission_letters import read_letter_sources


def write_rows(path, rows):
    """Write synthetic localized fixtures using their native table format."""
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def change_field(root, table, column, value, *, key=501, language=None):
    """Replace a fixture cell in one locale or all mounted locales."""
    for path in root.glob(f"UpdateResPackage/ResData/{language or '*'}/Table/{table}_JD.txt"):
        with path.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream, delimiter="\t"))
        next(row for row in rows if row["Id"] == str(key))[column] = value
        write_rows(path, rows)


@pytest.fixture
def letters(tmp_path):
    """Mount an automatic self-dialogue and its optional group in two locales."""
    base = {
        "Id": 501,
        "IsClientMis": 0,
        "MisType": 3,
        "LogicType": 3,
        "NextMisID0": 502,
        "SubMisType": -1,
        "LimitID": 501,
        "BonusID": 501,
        "LogicID0": 5010,
        "LogicID1": -1,
        "LogicID2": -1,
        "ScriptID": -1,
        "AutoAccept": 1,
        "AutoAcceptTrigerType": 11,
        "AutoComit": 0,
        "EventTriggerID": -1,
        "RealMisId": -1,
        "ChapterID": -1,
        "StatisticsID": -1,
        "MissionTrackType": -1,
        "IsCanAskHelp": 0,
        "IsFriendMis": 0,
        "MisGuideId": -1,
        "AddSpeedBuff": 0,
        "AutoSendMailWriterName": "",
        "AutoSendMailContent": "",
        **{f"MisStateNeedMove{index}": -1 for index in range(1, 5)},
    }
    dictionary = {
        "Id": 501,
        "AceptDesc": 5011,
        "ComitDesc": 5012,
        "OptDesc": 5013,
        "MainUIDec": "A private letter arrived.",
        "TraceText0": "Read the letter",
        "ProgressText0": "0/1",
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
        "IsAutoSearch": 0,
        "AutoBattleAfterSearch": 0,
        "SkipAcceptUI": 0,
        "SkipComitUI": 0,
        "InUnAceptList": 1,
        "SearchMove": 1,
        "IsAutoPickUp": 0,
        "PrepareAutoPickupTime": 0,
        "ShowPermanentEffect": 0,
    }
    for prefix, suffix in (("Acept", ""), ("Comit", ""), ("Tar", "0"), ("Tar", "1"), ("Tar", "2")):
        dictionary.update(
            {f"{prefix}{field}{suffix}": -1 for field in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ")}
        )
        dictionary[f"{prefix}PosIsFly{suffix}" if suffix else f"{prefix}IsFly"] = 0
    dialogue = {
        "Id": 50110,
        "GroupID": 5011,
        "CameraType": 1,
        "SpeakerType": 1,
        "SpeakerID": -1,
        "Content": "A letter?",
        "LifeTime": 3,
        "SoundID": -1,
        "EffectID": -1,
        "AnimID": -1,
        "IsBlank": 0,
    }
    for language in ("EN", "ES"):
        directory = tmp_path / "UpdateResPackage/ResData" / language / "Table"
        directory.mkdir(parents=True)
        write_rows(directory / "MisBase_JD.txt", [base, base | {"Id": 502, "NextMisID0": -1}])
        write_rows(directory / "MisDictionary_JD.txt", [dictionary | {"TraceText0": f"{language} title"}])
        write_rows(
            directory / "MisDialog_JD.txt",
            [
                dialogue | {"Content": f"{language} prompt"},
                dialogue | {"Id": 50120, "GroupID": 5012, "Content": f"{language} body"},
                dialogue | {"Id": 50121, "GroupID": 5012, "Content": f"{language} response"},
            ],
        )
    return tmp_path


def test_letter_has_numeric_dialogue_sources_and_no_physical_counter(letters):
    """Use exact active lines and preserve an absent optional group across locales."""
    result = read_letter_sources(letters, {501, 999})
    letter = result[501]
    assert letter == {
        "reason": None,
        "source": "quest_dialogue",
        "logic_id": 5010,
        "limit_id": 501,
        "trigger": 11,
        "parents": [],
        "skip_accept_ui": 0,
        "accept_group": 5011,
        "completion_group": 5012,
        "option_group": 5013,
        "accept_lines": [50110],
        "completion_lines": [50120, 50121],
        "option_lines": [],
    }
    assert result[999]["reason"] == "unknown_mission"


@pytest.mark.parametrize(
    ("table", "column", "value", "key", "reason"),
    [
        ("MisBase", "AutoAcceptTrigerType", 1, 501, "unsupported_shape"),
        ("MisBase", "IsClientMis", 1, 501, "unsupported_shape"),
        ("MisBase", "LogicID1", 910, 501, "additional_condition"),
        ("MisBase", "ScriptID", 810, 501, "additional_condition"),
        ("MisBase", "EventTriggerID", 501, 501, "additional_condition"),
        ("MisBase", "RealMisId", 18, 501, "additional_condition"),
        ("MisBase", "StatisticsID", 18, 501, "additional_condition"),
        ("MisBase", "ChapterID", 18, 501, "additional_condition"),
        ("MisBase", "MissionTrackType", 18, 501, "additional_condition"),
        ("MisBase", "AutoSendMailContent", "A mailed item", 501, "mailbox_delivery"),
        ("MisDictionary", "TarNpcSceneID2", 91, 501, "physical_or_item_condition"),
        ("MisDictionary", "TarPosX1", 0, 501, "physical_or_item_condition"),
        ("MisDictionary", "UsableItemID", 123, 501, "physical_or_item_condition"),
        ("MisDictionary", "ShowPermanentEffect", 1, 501, "physical_or_item_condition"),
        ("MisDictionary", "SkipComitUI", 1, 501, "physical_or_item_condition"),
        ("MisDictionary", "ProgressText1", "0/1", 501, "unverified_read_objective"),
        ("MisDictionary", "TraceText1", "Do another action", 501, "unverified_read_objective"),
        ("MisDictionary", "TraceText0", "-1", 501, "unverified_read_objective"),
        ("MisDictionary", "ComitDesc", 7711, 501, "unverified_dialogue"),
        ("MisDictionary", "OptDesc", -5, 501, "unverified_dialogue"),
        ("MisDialog", "SpeakerType", 0, 50120, "unverified_dialogue"),
        ("MisDialog", "EffectID", 20, 50120, "unverified_dialogue"),
        ("MisDialog", "AnimID", 20, 50120, "unverified_dialogue"),
        ("MisDialog", "SoundID", 20, 50120, "unverified_dialogue"),
        ("MisDialog", "Content", "", 50120, "unverified_dialogue"),
    ],
)
def test_letter_rejects_an_independent_condition(letters, table, column, value, key, reason):
    """Reject additional admission, item, contact and dialogue effects."""
    change_field(letters, table, column, value, key=key)
    assert read_letter_sources(letters, {501})[501]["reason"] == reason


def test_disagreement_in_dialogue_lines_refuses_the_source(letters):
    """A translation cannot substitute a different self-dialogue line."""
    change_field(letters, "MisDialog", "Id", 99121, key=50121, language="ES")
    assert read_letter_sources(letters, {501})[501]["reason"] == "unverified_dialogue"


def test_hidden_acceptance_is_recorded_and_parent_is_not_discarded(letters):
    """Retain the source hint and prerequisite identity without granting either."""
    change_field(letters, "MisDictionary", "SkipAcceptUI", 1)
    change_field(letters, "MisBase", "NextMisID0", 501, key=502)
    letter = read_letter_sources(letters, {501})[501]
    assert letter["reason"] is None
    assert letter["skip_accept_ui"] == 1
    assert letter["parents"] == [502]


def test_duplicate_line_identity_rejects_even_when_the_other_group_is_unrelated(letters):
    """The client must never resolve the same line ID to two different groups."""
    for path in letters.glob("UpdateResPackage/ResData/*/Table/MisDialog_JD.txt"):
        with path.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream, delimiter="\t"))
        rows.append(rows[1] | {"GroupID": "9923"})
        write_rows(path, rows)
    assert read_letter_sources(letters, {501})[501]["reason"] == "unverified_dialogue"


def test_numeric_locale_conflict_fails_closed(letters):
    """The imported dictionary reference must agree in all mounted languages."""
    change_field(letters, "MisDictionary", "ComitDesc", 5011, language="ES")
    with pytest.raises(ValueError, match="inconsistent MisDictionary"):
        read_letter_sources(letters, {501})
