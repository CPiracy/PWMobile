"""Check independently reviewed dialogue facts across mounted locales."""

import csv
import math

import pytest
from quest_dialogue_contacts import _read_partitioned, review_contacts

from pwm.config import mission_dialogues as dialogues


def write_rows(directory, table, rows):
    """Write a small localized catalog table with complete columns."""
    with (directory / f"{table}_JD.txt").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


@pytest.mark.parametrize(
    "problem",
    [
        "none",
        "position",
        "actor",
        "locale",
        "membership",
        "flight",
        "event",
        "report_only",
        "report_only_membership",
        "report_only_speaker",
        "report_only_event",
        "report_only_flight",
        "partial_target",
    ],
)
def test_review_contacts_preserves_independent_evidence(tmp_path, problem):
    """Keep the contact, dialogue, flight and script evidence independently verifiable."""
    catalog = {10: (False, {}, (3, 3)), 20: (False, {}, (3, 3))}
    for locale in ("EN", "ES"):
        directory = tmp_path / "UpdateResPackage" / "ResData" / locale / "Table"
        directory.mkdir(parents=True)
        bases, dictionaries = [], []
        for key in catalog:
            bases.append(
                {
                    "Id": key,
                    "ScriptID": 3302,
                    "EventTriggerID": 100 if key == 10 and problem in ("event", "report_only_event") else -1,
                    "LogicID1": -1,
                    "LogicID2": -1,
                    "AutoAccept": 1,
                    "AutoComit": 0,
                    "AutoAcceptTrigerType": 1,
                    "RealMisId": -1,
                    "AutoSendMailWriterName": "",
                    "AutoSendMailContent": "",
                    **dict.fromkeys(dialogues._CONVERSATION_BASE_FLAGS, 0),
                }
            )
            row = {
                "Id": key,
                "ComitDesc": key + 100,
                **dict.fromkeys(dialogues._CONVERSATION_DICTIONARY_FLAGS, 0),
                **dict.fromkeys(dialogues._SECONDARY_POSITIONS, -1),
                "SkipAcceptUI": 0,
                "AutoBattleAfterSearch": 0,
                "SearchMove": 0,
            }
            for prefix, suffix in (("Acept", ""), ("Tar", "0"), ("Comit", "")):
                values = (-1, -1, -1, -1, -1) if prefix == "Acept" else (6, 39, 2, 3, 4)
                for field, value in zip(("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ"), values, strict=True):
                    row[prefix + field + suffix] = value
                row[prefix + ("PosIsFly" if prefix == "Tar" else "IsFly") + suffix] = 0
            if key == 10:
                if problem == "position":
                    row["TarPosX0"] = 3
                if problem == "actor":
                    row["TarNpcDataID0"] = 40
                if problem == "locale" and locale == "ES":
                    row["ComitPosX"] = 3
                if problem == "flight":
                    row["TarPosIsFly0"] = 1
                if problem.startswith("report_only"):
                    for field in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ"):
                        row[f"Tar{field}0"] = -1
                if problem == "partial_target":
                    row["TarPosX0"] = -1
                if problem == "report_only_flight":
                    row["ComitIsFly"] = 1
            dictionaries.append(row)
        write_rows(directory, "MisBase", bases)
        write_rows(directory, "MisDictionary", dictionaries)
        write_rows(
            directory,
            "NpcAttr",
            [
                {
                    "Id": 39,
                    "DialogID": 44,
                    "ForceId": 1,
                    **dict.fromkeys((k for k in dialogues._PEACEFUL_NPC_FIELDS if k != "ForceId"), 0),
                }
            ],
        )
        dialog = {
            "Id": 44,
            **dict.fromkeys(dialogues._DIALOGUE_COLUMNS, -1),
            "MisID1": 20,
            "MisID2": -1 if problem in ("membership", "report_only_membership") else 10,
        }
        write_rows(directory, "NpcDialog", [dialog])
        write_rows(
            directory,
            "MisDialog",
            [
                {
                    "Id": key,
                    "GroupID": key + 100,
                    "SpeakerType": 0,
                    "SpeakerID": 40 if key == 10 and problem == "report_only_speaker" else 39,
                }
                for key in catalog
            ],
        )

    result = review_contacts(tmp_path, [10, 20], catalog=catalog)
    assert set(result) == {10, 20}
    assert result[20]["script_only"] and result[20]["lone_report_speaker"]
    target = result[10]
    assert target["script_required"]
    if problem.startswith("report_only"):
        assert not target["membership"] and target["target"] is None
        assert not target["script_only"] and not target["report_speaker"]
        assert target["report_target"] == 39 and target["report_scene"] == 6
        assert target["report_position"] == [2.0, 3.0, 4.0]
        assert target["report_only_membership"] is (problem != "report_only_membership")
        assert target["report_only"] is (problem not in {"report_only_membership", "report_only_speaker"})
        assert target["report_only_script_only"] is (problem == "report_only")
        return
    assert not target["report_only"]
    assert target["membership"] is (problem not in {"position", "actor", "locale", "membership", "partial_target"})
    assert target["script_only"] is (problem == "none")
    if target["membership"]:
        assert target["target"] == 39 and target["scene"] == 6 and target["position"] == [2.0, 3.0, 4.0]
    if problem != "none":
        assert target["reasons"]


def test_missing_table_does_not_split_every_record():
    """Keep the diagnostic scan bounded when an entire table is missing."""
    keys = set(range(1, 1001))
    calls = []

    def missing(selected):
        """Emulate a missing localized table for every requested partition."""
        calls.append(selected)
        raise ValueError("Missing catalog table")

    result, conflicts = _read_partitioned(keys, missing)
    assert not result and conflicts == keys
    assert len(calls) <= 1 + 4 * math.ceil(math.log2(len(keys)))
