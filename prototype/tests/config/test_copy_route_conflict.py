import struct
from contextlib import nullcontext

import pytest

from pwm.api.local_world import LocalWorldServer
from pwm.config.acceptance import acceptance_gaps
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.navigation import PoleGrid


@pytest.fixture
def copy_profile():
    """Build two missions with independent professions and one shared battle scene."""
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1) + cell * 3)
    position = (0.25, 2.5, 0.25)
    source = Scene(11, position, ground=ground, require_ground_contact=True, recovery_point=position)
    destination = Scene(
        185,
        position,
        ground=ground,
        require_ground_contact=True,
        recovery_point=position,
        exit_to=11,
        environment_id=9,
        npcs=(SceneNpc(7001, 2001, position, 1, 3), SceneNpc(7002, 2002, position, 1, 3)),
    )
    guide = {"data_id": 3001, "position": list(position), "radius": 1}

    def mission(mission_id, profession, target):
        """Define an independently admitted battle on the common destination."""
        return {
            "mission_id": mission_id,
            "scene_class": source.class_id,
            "npc": guide,
            "prerequisite_id": None,
            "action": {
                "copy_scene": {
                    "scene_class": destination.class_id,
                    "min_level": 1,
                    "profession": profession,
                    "excluded_missions": [],
                    "defeat_targets": [target],
                }
            },
        }

    options = {
        "quest": [mission(901, 1, 7001), mission(902, 2, 7002)],
        "extra_scenes": (destination,),
        "combat": {
            "attacks": [
                {
                    "profession": job,
                    "skill_id": 1700 + job,
                    "min_level": 1,
                    "damage": 10,
                    "radius": 1,
                    "cooldown_ms": 1000,
                }
                for job in (1, 2)
            ],
            "targets": [
                {"scene_class": destination.class_id, "server_id": 7001, "hp": 1, "requires_mission": 901},
                {"scene_class": destination.class_id, "server_id": 7002, "hp": 1, "requires_mission": 902},
            ],
        },
    }
    return source, options


@pytest.mark.parametrize(
    ("scripted", "shared"), [((), True), ((901,), True), ((902,), True), ((901, 902), True), ((901,), False)]
)
@pytest.mark.parametrize("entrypoint", ["preflight", "runtime"])
def test_scripted_battle_requires_exclusive_scene_route(copy_profile, scripted, shared, entrypoint, tmp_path):
    """Reject a battle whose actors are hidden by another mission's scripted phases."""
    source, options = copy_profile
    if not shared:
        options["quest"].pop()
        options["combat"]["targets"].pop()
    conflict = bool(scripted and shared)
    for mission in options["quest"]:
        if mission["mission_id"] in scripted:
            mission["action"]["copy_scene"].update(events=[{"story": 601}], return_position=list(source.spawn))

    if entrypoint == "preflight":
        gaps = [gap for gap in acceptance_gaps(source, options) if "shares scripted copy" in gap]
        assert bool(gaps) is conflict
        return
    check = pytest.raises(ValueError, match="shares scripted copy|unique route") if conflict else nullcontext()
    with (
        LocalWorldServer(
            tmp_path / "copy.sqlite3", port=0, accounts={"local": "local-mixed-copy-route-synthetic"}
        ) as web,
        check,
        GlobalGameServer(web, 0, source, send_mask=b"fixture", **options),
    ):
        pass
