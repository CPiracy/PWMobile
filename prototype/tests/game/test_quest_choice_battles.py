"""Check battle replies against small independent mounted tables."""

from types import SimpleNamespace

import attach_quest_defeats as author
import pytest
import quest_choice_battles as battle
import test_quest_campaign as campaign

from pwm.game.global_game import SceneNpc

author_world = campaign.author_world


@pytest.mark.parametrize("mismatched", [False, True])
def test_menu_trials_use_all_slots_and_keep_foreign_visitors(tmp_path, monkeypatch, mismatched, author_world):
    """Offer the actual mounted fights only to the owners of the selected replies."""
    table = tmp_path / "UpdateResPackage/ResData/EN/Table"
    table.mkdir(parents=True)
    links = {960: [474, 972], 966: [669, 967], 970: [779, 971]}
    counts = {474: 4, 669: 1, 967: 1, 779: 10}
    (table / "MisBase_JD.txt").write_text(
        "Id\tIsClientMis\tNextMisID0\tNextMisID1\n"
        + "".join(f"{key}\t0\t{a}\t{b}\n" for key, (a, b) in links.items())
        + "".join(f"{key}\t0\t-1\t-1\n" for key in counts),
        encoding="utf-8",
    )
    (table / "MisDictionary_JD.txt").write_text(
        "Id\tTarNpcDataID0\tTarNpcDataID1\tTarNpcDataID2\tProgressText0\n"
        + "".join(f"{key}\t{1000 + key}\t-1\t-1\t0/{total}\n" for key, total in counts.items()),
        encoding="utf-8",
    )
    (table / "NpcAttr_JD.txt").write_text(
        "Id\tForceId\tCombatNPC\n" + "".join(f"{1000 + key}\t3\t1\n" for key in counts), encoding="utf-8"
    )
    scenes, _ = author_world
    scenes[11].npcs = (SceneNpc(2005657, 5657, (0.0, 0.0, 0.0), 1, 1),)
    scenes[188].start_professions = ()
    scenes[38] = SimpleNamespace(start_professions=(2,), npcs=())
    monkeypatch.setattr(
        author, "trial_points", lambda scene, count, *, reusable: iter((float(i), 0.0, 0.0) for i in range(count))
    )
    if mismatched:
        links[966][0] = 200
    npc = {"position": [0.0, 0.0, 0.0], "data_id": 5657, "radius": 0.8}
    menus = {
        key: {
            "mission_id": key,
            "npc": npc,
            "turn_in_npc": npc,
            "scene_class": 11,
            "prerequisite_id": 1,
            "action": {"choose_branch": {"left_mission_id": a, "right_mission_id": b}},
        }
        for key, (a, b) in links.items()
    }
    if mismatched:
        with pytest.raises(ValueError, match="669"):
            battle.build_choice_battles(tmp_path, campaign.CONFIG, scenes, {}, menus)
        assert not scenes[188].npcs
        return
    rows, actors, targets = battle.build_choice_battles(tmp_path, campaign.CONFIG, scenes, {}, menus)
    assert len(actors[188]) == len(targets) == sum(counts.values())
    assert len({a.server_id for a in actors[188]}) == len(targets)
    assert {row["mission_id"] for row in rows} == counts.keys()
    for row in rows:
        key = row["mission_id"]
        arena = row["action"]["copy_scene"]
        assert row["prerequisite_id"] == row["choice_prerequisite"]
        assert key in links[row["prerequisite_id"]]
        assert len(arena["defeat_targets"]) == counts[key]
        assert arena["professions"] == [2, 4]
