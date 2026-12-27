"""Verify restorable recovery points and routes in an explicitly selected profile."""

import os
from pathlib import Path

from acceptance_navigation import route_to

from pwm.config.base import read_json_profile
from pwm.config.documents import ConfigFiles
from pwm.config.recovery import inspect_point
from pwm.config.scenario import resolve_scenario
from pwm.config.scene_sources import local_scene_sources
from pwm.config.world import game_options, parse_options
from pwm.game.global_missions import MissionArea
from pwm.game.global_phoenix import DESTINATION, SOURCE
from pwm.game.navigation import wire_height


def test_profile_recovery_paths(tmp_path):
    """Check all loaded Safe points and routes without opening a world or sockets.

    Args:
        tmp_path: Disposable directory for a placeholder framing input.
    """
    profiles = [Path(path) for path in os.environ["PWM_ACCEPTANCE_PROFILE"].split(os.pathsep)]
    scenario = resolve_scenario(ConfigFiles.load(profiles))
    framing = tmp_path / "frame.bin"
    framing.write_bytes(b"synthetic")
    scenario["game_send_mask_file"] = framing
    _, args = parse_options(
        [],
        database=":memory:",
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=True,
        scenario=scenario,
    )
    primary, options = game_options(args, report_recovery=True)
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    _, sources = local_scene_sources(args.game_profession_cdn_root)
    expected = sources | {1333} | set(args.game_local_derivatives or ())
    if SOURCE in scenes:
        expected.add(SOURCE)
    if DESTINATION in scenes or (SOURCE in scenes and scenes[SOURCE].phoenix_readiness):
        expected.add(DESTINATION)
        assert SOURCE in scenes and DESTINATION in scenes
        assert scenes[SOURCE].phoenix_readiness
        assert scenes[SOURCE].party_instance_size == 3
        assert scenes[DESTINATION].exit_to == SOURCE
    private = {key for key, scene in scenes.items() if scene.exit_to is not None} - expected
    documents = (
        read_json_profile(profile) if isinstance(profile, Path) else profile
        for profile in (args.game_scene, *(args.game_extra_scene or ()))
    )
    configured = {profile["class_id"] for profile in documents}
    assert set(scenes) == expected | private | configured
    assert options["recovery_cast_ms"] == 6000

    for scene in scenes.values():
        assert scene.accepts_entry_position(scene.spawn, scene.ground_profile), scene.class_id
        safe = scene.recovery_point
        assert safe is not None, scene.class_id
        check = inspect_point(scene, safe, catalog=False)
        assert check["restorable"] and check["valid_return"], scene.class_id
        if scene.class_id in private:
            assert check["round_trip_steps"], scene.class_id
        else:
            assert set(check["round_trip_steps"]) == {"+x", "-x", "+z", "-z"}, scene.class_id

        if safe == scene.spawn:
            continue
        spawn_entry = tuple(map(wire_height, scene.spawn))
        for authoritative, start, destination in (
            (scene.spawn, spawn_entry, safe),
            (safe, check["entry_position"], scene.spawn),
            (safe, check["correction_position"], scene.spawn),
        ):
            area = MissionArea(destination, 0.5)
            previous = authoritative
            for point in route_to(scene, start, area):
                point = tuple(map(wire_height, point))
                assert scene.accepts_saved_position(point, scene.ground_profile), scene.class_id
                assert scene.accepts_move(previous, point), scene.class_id
                assert scene.accepts_move(point, previous), scene.class_id
                previous = point
            assert scene.reaches_objective(previous, area, inclusive=False), scene.class_id
