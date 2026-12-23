"""Resolve cultivation milestones from mounted numeric rank relationships."""

import csv

import pytest

from pwm.config.mission_catalog import read_mission_links
from pwm.config.mission_cultivation import cultivation_fact_met, read_trial_rank, resolve_cultivation
from pwm.config.mission_rank_routes import RankRoutePolicy, resolve_trial_rank
from pwm.game.global_missions import parse_mission

LIMIT_FIELDS = (
    "DefaultMisLimit",
    "YaoShouMisLimit",
    "YaoJingMisLimit",
    "YuMangMisLimit",
    "YuLingMisLimit",
    "WuXiaMisLimit",
    "FaShiMisLimit",
    *(f"ProfessionMissLimit{i}" for i in range(1, 11)),
)


def write_table(root, table, rows):
    """Write independent agreeing numeric catalog fixtures in two locales.

    Args:
        root: Isolated catalog directory.
        table: Mounted table name.
        rows: Synthetic numeric records.
    """
    for locale in ("en", "cn"):
        folder = root / "UpdateResPackage" / "ResData" / locale / "Table"
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / f"{table}_JD.txt").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, rows[0].keys(), delimiter="\t")
            writer.writeheader()
            writer.writerows(rows)


def fixture(root, *, ambiguous=False):
    """Create a neutral milestone and a paired rank fork with known successors.

    Args:
        root: Isolated catalog directory.
        ambiguous: Remove one successor that uniquely distinguishes the paired ranks.
    """
    missions = [
        (101, 1001, 201, -1, 2, 3, 10),
        (102, 1002, 202, 203, 2, 3, 10),
        (103, 1003, -1, -1, 2, 3, 10),
        (104, 1004, 205, -1, 2, 3, 10),
        (201, 2001, -1, -1, 1, 13, 999),
        (202, 2002, -1 if ambiguous else 103, -1, 1, 13, 999),
        (203, 2003, 104, -1, 1, 13, 999),
        (204, 2004, -1, -1, 1, 5, 167),
        (205, 2005, -1, -1, 2, 5, 183),
    ]
    write_table(
        root,
        "MisBase",
        [
            dict(
                Id=i,
                LimitID=limit,
                IsClientMis=0,
                NextMisID0=n0,
                NextMisID1=n1,
                MisType=kind,
                LogicType=logic,
                LogicID0=logic_id,
            )
            for i, limit, n0, n1, kind, logic, logic_id in missions
        ],
    )
    ranks = [
        (0, -1, -1, 1, -1, -1, 2),
        (1, -1, -1, 2, 3, 1001, 5),
        (2, 0, 3, 4, -1, 1002, 10),
        (3, 1, 2, 5, -1, 1002, 10),
        (4, 0, 5, -1, -1, 1003, 20),
        (5, 1, 4, -1, -1, 1004, 20),
    ]
    write_table(
        root,
        "XiuZhenLevel",
        [
            dict(
                Id=i,
                Camp=camp,
                OppositionXiuZhenLevel=opposition,
                NextXiuZhenLevel0=n0,
                NextXiuZhenLevel1=n1,
                OpenLevel=level,
                **{field: limit if field == "DefaultMisLimit" else -1 for field in LIMIT_FIELDS},
            )
            for i, camp, opposition, n0, n1, limit, level in ranks
        ],
    )
    write_table(
        root,
        "XiuZhenLevelUp",
        [
            dict(Id=i, XianXiuZhenID=xian, MoXiuZhenID=mo)
            for i, xian, mo in [(1, 0, 0), (11, 1, 1), (21, 2, 3), (31, 4, 5)]
        ],
    )


def test_authored_neutral_rank_only_fills_a_missing_reference(tmp_path):
    """Keep local rank assignments subordinate to the mounted trial graph.

    Args:
        tmp_path: Synthetic mission and rank catalogs.
    """
    fixture(tmp_path)
    resolved = resolve_cultivation(tmp_path, {204}, fallback={204: 1})[204]
    assert resolved["source"] == "authored"
    assert resolved["rank_id"] == 1 and resolved["min_level"] == 11
    assert resolved["parent"] is None
    assert not cultivation_fact_met(resolved, rank_id=1, camp=-1, level=10)
    assert cultivation_fact_met(resolved, rank_id=1, camp=-1, level=11)
    for fallback in ({201: 2}, {204: 37}, {204: True}, {209: 1}):
        with pytest.raises(ValueError):
            resolve_cultivation(tmp_path, {201, 204}, fallback=fallback)


def test_resolves_neutral_and_distinguishes_paired_ranks(tmp_path):
    """Use exact graph and limit evidence to distinguish branch-specific milestones."""
    fixture(tmp_path)
    bindings = resolve_cultivation(tmp_path, {201, 202, 203, 204, 205})
    assert bindings[201]["rank_id"] == 1
    assert bindings[201]["camp"] == -1
    assert bindings[201]["min_level"] == 11
    assert bindings[201]["min_role_level"] == 5
    assert bindings[201]["parent"] == 101
    assert bindings[202]["rank_id"] == 2 and bindings[202]["camp"] == 0
    assert bindings[203]["rank_id"] == 3 and bindings[203]["camp"] == 1
    assert bindings[202]["parent"] == bindings[203]["parent"] == 102
    assert bindings[204]["status"] != "ready"
    assert "rank_id" not in bindings[204]
    assert bindings[205]["rank_id"] == 5 and bindings[205]["min_level"] == 31
    assert bindings == resolve_cultivation(tmp_path, bindings.keys(), catalog=read_mission_links(tmp_path))
    for rank, camp in ((4, 0), (5, 1)):
        assert cultivation_fact_met(bindings[201], rank_id=rank, camp=camp, level=31)


@pytest.mark.parametrize(
    ("rank", "camp", "level", "expected"),
    [
        (1, -1, 11, False),
        (2, 0, 21, True),
        (2, 1, 21, False),
        (3, 1, 21, False),
        (4, 0, 31, True),
        (5, 1, 31, False),
        (4, 0, 30, False),
        (99, 0, 99, False),
        (2, None, 21, False),
    ],
)
def test_cultivation_fact_requires_a_known_reached_rank_and_camp(tmp_path, rank, camp, level, expected):
    """Accept only an earned rank in the same or subsequent confirmed lineage."""
    fixture(tmp_path)
    binding = resolve_cultivation(tmp_path, {202})[202]
    assert cultivation_fact_met(binding, rank_id=rank, camp=camp, level=level) is expected


def test_rejects_unproven_paired_rank(tmp_path):
    """An absent downstream trial cannot be replaced with a slot-order assumption."""
    fixture(tmp_path, ambiguous=True)
    binding = resolve_cultivation(tmp_path, {202})[202]
    assert binding["status"] != "ready"
    assert "rank_id" not in binding
    assert not cultivation_fact_met(binding, rank_id=2, camp=0, level=21)


@pytest.mark.parametrize(
    ("name", "original", "conflict"),
    [
        ("XiuZhenLevelUp", "21\t2\t3", "21\t4\t3"),
        ("XiuZhenLevel", "2\t0\t3\t4", "2\t1\t3\t4"),
    ],
)
def test_refuses_localized_rank_disagreement(tmp_path, name, original, conflict):
    """A conflicting numeric table cannot silently redefine a rank."""
    fixture(tmp_path)
    path = tmp_path / "UpdateResPackage/ResData/en/Table" / f"{name}_JD.txt"
    path.write_text(path.read_text().replace(original, conflict))
    with pytest.raises(ValueError):
        resolve_cultivation(tmp_path, {202})


def test_rejects_missing_cultivation_table_in_one_locale(tmp_path):
    """A locale supplying only one cultivation table cannot establish a full snapshot."""
    fixture(tmp_path)
    (tmp_path / "UpdateResPackage/ResData/en/Table/XiuZhenLevelUp_JD.txt").unlink()
    with pytest.raises(ValueError, match="cultivation catalog languages"):
        resolve_cultivation(tmp_path, {202})


@pytest.mark.parametrize(
    ("trial", "target", "rank", "expected"),
    [
        (101, 11, 1, -1),
        (102, 21, 2, None),
        (102, 21, 3, None),
        (101, 21, 1, None),
        (101, 11, 2, None),
        (103, 31, 4, 0),
        (999, 11, 1, None),
    ],
)
def test_trial_rank_requires_unique_matching_source_limit_and_threshold(tmp_path, trial, target, rank, expected):
    """Prove the rank only when the exact trial limit and configured stage uniquely agree."""
    fixture(tmp_path)
    if expected is None:
        with pytest.raises(ValueError):
            read_trial_rank(tmp_path, mission_id=trial, target_level=target, rank_id=rank)
        return
    result = read_trial_rank(tmp_path, mission_id=trial, target_level=target, rank_id=rank)
    assert result["rank_id"] == rank and result["camp"] == expected
    assert result["milestone_level"] == target


def test_trial_rank_rejects_an_orphaned_source_rank(tmp_path):
    """An exact limit and threshold do not prove an unlinked advancement."""
    fixture(tmp_path)
    for locale in ("en", "cn"):
        path = tmp_path / "UpdateResPackage/ResData" / locale / "Table/XiuZhenLevel_JD.txt"
        path.write_text(path.read_text().replace("0\t-1\t-1\t1\t-1", "0\t-1\t-1\t-1\t-1"))
    with pytest.raises(ValueError):
        read_trial_rank(tmp_path, mission_id=101, target_level=11, rank_id=1)


@pytest.mark.parametrize(
    "minimum,events,target,expected",
    [(5, True, 11, True), (4, True, 11, False), (5, False, 11, False), (5, True, 21, False)],
)
def test_runtime_trial_binding_requires_playable_and_admitted_copy(tmp_path, minimum, events, target, expected):
    """The selected rank must correspond to an executable trial enforcing the source level."""
    fixture(tmp_path)
    policy = RankRoutePolicy.model_validate({"trial_binding": {"mission_id": 101, "rank_id": 1}})
    copy = {"scene_class": 12, "min_level": minimum, "profession": 1, "excluded_missions": []}
    if events:
        copy.update(events=[{"trigger": [1, 763]}], return_position=[0, 0, 0])
    mission = parse_mission(
        {
            "mission_id": 101,
            "scene_class": 11,
            "npc": {"data_id": 602, "position": [0, 0, 0], "radius": 1},
            "action": {"copy_scene": copy},
        },
        None,
    )
    if not expected:
        with pytest.raises(ValueError):
            resolve_trial_rank(tmp_path, policy, 101, target, {101: mission})
    else:
        proof = resolve_trial_rank(tmp_path, policy, 101, target, {101: mission})
        assert proof["trial_min_role_level"] == 5 and proof["trial_professions"] == [1]
