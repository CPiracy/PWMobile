"""Verify numeric destination resolution without assuming travel admission."""

import pytest

from pwm.config.mission_destinations import locate_mission_destinations


@pytest.mark.parametrize(
    "target, successor, expected, reason",
    [
        (10, 20, 20, "portal_confirmed"),
        (10, 21, 21, "portal_confirmed"),
        (10, -1, None, "ambiguous_portal"),
        (10, 99, None, "ambiguous_portal"),
        (20, 99, 20, "direct_private"),
        (11, 99, 11, "direct_public"),
        (12, -1, None, "portal_unconfirmed"),
        (12, 22, 22, "portal_confirmed"),
        (-1, 20, None, "missing_target"),
        (99, 20, None, "unknown_target"),
    ],
)
def test_locate_destinations(tmp_path, target, successor, expected, reason):
    """Require both a matching portal entrance and an unambiguous successor contact.

    Args:
        tmp_path: Isolated mounted table fixture.
        target: Mounted first target scene.
        successor: Scene containing the next server contact.
        expected: Confirmed destination, or None without sufficient evidence.
        reason: Expected resolution result.
    """
    giver, delivery = (10, 11) if target == 11 else (-1, -1)
    for locale in ("CN", "EN"):
        table = tmp_path / "UpdateResPackage" / "ResData" / locale / "Table"
        table.mkdir(parents=True)
        (table / "MisDictionary_JD.txt").write_text(
            "Id\tAceptNpcSceneID\tComitNpcSceneID\tTarNpcSceneID0\tTarPosX0\tTarPosY0\tTarPosZ0\n"
            f"1\t{giver}\t{delivery}\t{target}\t1.5\t2\t3\n"
            f"2\t-1\t{successor}\t-1\t-1\t-1\t-1\n"
        )
        (table / "SceneClass_JD.txt").write_text(
            "Id\tType\tCopySceneID\tNear_SceneID\tNear_x\tNear_y\tNear_z\n"
            "10\t1\t0\t10\t0\t0\t0\n"
            "11\t1\t0\t11\t0\t0\t0\n"
            "12\t1\t0\t12\t0\t0\t0\n"
            "20\t2\t100\t10\t1.5\t2\t3\n"
            "21\t2\t101\t10\t1.5\t2\t3\n"
            "22\t2\t102\t12\t1.5\t2\t3\n"
        )
    catalog = {1: (False, {"NextMisID0": 2}, (3, 7)), 2: (False, {}, (3, 3))}
    evidence = locate_mission_destinations(tmp_path, {1}, catalog=catalog)[1]
    assert evidence["destination_scene"] == expected
    assert evidence["reason"] == reason
    if target == 10:
        assert evidence["portal_scene"] == 10
        assert evidence["portal_position"] == [1.5, 2.0, 3.0]
        assert evidence["portal_candidates"] == [20, 21]


@pytest.mark.parametrize(
    ("problem", "expected", "reason"),
    [
        (None, 20, "portal_confirmed"),
        ("missing_point", None, "ambiguous_portal"),
        ("competing_target", None, "conflicting_successor_scenes"),
        ("branch", None, "ambiguous_portal"),
        ("other_parent", None, "ambiguous_portal"),
    ],
)
def test_portal_confirmation_from_unique_successor_objective(tmp_path, problem, expected, reason):
    """Use a grounded numeric successor target only when its graph identifies the portal.

    Args:
        tmp_path: Isolated mounted table fixture.
        problem: Optional competing scene, missing target or graph ambiguity.
        expected: Confirmed private destination, if any.
        reason: Resolution diagnostic.
    """
    for locale in ("CN", "EN"):
        table = tmp_path / "UpdateResPackage" / "ResData" / locale / "Table"
        table.mkdir(parents=True)
        delivery = 21 if problem == "competing_target" else -1
        x = -1 if problem == "missing_point" else 2
        (table / "MisDictionary_JD.txt").write_text(
            "Id\tAceptNpcSceneID\tComitNpcSceneID\tTarNpcSceneID0\tTarPosX0\tTarPosY0\tTarPosZ0\n"
            f"1\t10\t-1\t10\t1.5\t2\t3\n2\t-1\t{delivery}\t20\t{x}\t2\t3\n"
            "3\t-1\t-1\t21\t2\t2\t3\n"
        )
        (table / "SceneClass_JD.txt").write_text(
            "Id\tType\tCopySceneID\tNear_SceneID\tNear_x\tNear_y\tNear_z\n"
            "10\t1\t0\t10\t0\t0\t0\n"
            "20\t2\t100\t10\t1.5\t2\t3\n"
            "21\t2\t101\t10\t1.5\t2\t3\n"
        )
    catalog = {1: (False, {"NextMisID0": 2}, (3, 7)), 2: (False, {}, (3, 2)), 3: (False, {}, (3, 2))}
    if problem == "branch":
        catalog[1][1]["NextMisID1"] = 3
    elif problem == "other_parent":
        catalog[3][1]["NextMisID0"] = 2
    evidence = locate_mission_destinations(tmp_path, {1}, catalog=catalog)[1]
    assert evidence["destination_scene"] == expected
    assert evidence["reason"] == reason
    if expected:
        assert evidence["portal_confirmation"] == "successor_target"
        assert evidence["successor_target_scenes"] == [20]
