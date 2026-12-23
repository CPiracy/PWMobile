"""Rank checked dialogue checkpoints without choosing an authored prerequisite."""

from types import SimpleNamespace

from letter_routes import objectives_for, rank_checkpoints

from pwm.game.global_missions import MissionArea


def test_exact_report_contact_ranks_first_and_every_option_needs_review():
    scene = SimpleNamespace(ground=SimpleNamespace(surfaces_at=lambda x, z: (2,)), accepts_move=lambda a, b: True)
    goal = MissionArea((3, 2, 1), 0.5)
    checkpoints = {1: (14, (2, 2, 1)), 2: (17, (3, 2, 1)), 3: (17, (3, 8, 1))}

    def planner(scene, start, area):
        if start[1] > 4:
            raise AssertionError
        return [area.position] if start != area.position else []

    result = rank_checkpoints(scene, [goal], 17, checkpoints, planner=planner, limit=3)
    assert [row["mission_id"] for row in result] == [2, 1, 3]
    assert [row["route_verified"] for row in result] == [True, True, False]
    assert all(row["manual_review"] for row in result)


def test_reach_objective_keeps_mounted_target_and_report_in_order():
    fields = dict(
        ComitNpcSceneID="6",
        ComitNpcDataID="17",
        ComitPosX="3",
        ComitPosY="2",
        ComitPosZ="1",
        TarNpcSceneID0="6",
        TarPosX0="2",
        TarPosY0="2",
        TarPosZ0="1",
    )
    goal = SimpleNamespace(kind="reach", radius=0.25)
    scene, npc, areas = objectives_for(fields, goal, {17: {"DialogRadius": "1.5"}})
    assert (scene, npc) == (6, 17)
    assert areas == [MissionArea((2, 2, 1), 0.25), MissionArea((3, 2, 1), 1.5)]
    assert objectives_for(fields | {"TarNpcSceneID0": "5"}, goal, {17: {"DialogRadius": "1.5"}}) is None


def test_speak_uses_only_the_real_report_contact():
    fields = dict(ComitNpcSceneID="6", ComitNpcDataID="17", ComitPosX="3", ComitPosY="2", ComitPosZ="1")
    assert objectives_for(fields, SimpleNamespace(kind="speak"), {17: {"DialogRadius": "1.5"}}) == (
        6,
        17,
        [MissionArea((3, 2, 1), 1.5)],
    )


def test_downstream_checkpoints_cannot_become_letter_prerequisites():
    from letter_routes import downstream_ids

    catalog = {1: (False, {"NextMisID0": 2}, (3, 3)), 2: (False, {}, (3, 3))}
    missions = {3: SimpleNamespace(prerequisites=(2,)), 4: SimpleNamespace(prerequisites=())}
    assert downstream_ids(catalog, missions, 1) == {1, 2, 3}
