"""Exercise loaded recovery profiles with and without a private group Safe."""

from struct import pack, unpack
from unittest.mock import patch

import pytest
import test_global_game as fixture
from loopback_client import integer, pending_packets
from protocol.fixture_fields import scalar_fields

from pwm.api.local_world import LocalWorldServer
from pwm.config.acceptance import acceptance_gaps
from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options
from pwm.db import visits
from pwm.game import local_party
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_phoenix import DESTINATION, SOURCE


def load_recovery_profile(tmp_path, *, safe, group, skill=True, named=False, restriction=None, fallback=None):
    """Load a checked city and room with the production scenario loader.

    Args:
        tmp_path: Private directory for the profile and resource tables.
        safe: Whether the city has a verified fallback.
        group: Enable group admission in addition to the ready check.
        skill: Provide the mounted cast time.
        named: Admit a fixed roster instead of arbitrary complete teams.
        restriction: Optional separate exit or duel condition for the source.
        fallback: Cast duration used only when mounted timing is absent.

    Returns:
        Parsed scene and game constructor settings.
    """
    for locale in ("en", "fr"):
        directory = tmp_path / "UpdateResPackage" / "ResData" / locale / "Table"
        directory.mkdir(parents=True)
        (directory / "ProfessionConfig_Com_JD.txt").write_text(
            "Id\tDefaultSceneClassId\tDefaultScenePosX\tDefaultScenePosY\tDefaultScenePosZ\tDataId0\tDataId1\n"
            "1\t6\t0.25\t2.5\t0.25\t17\t18\n"
        )
        if skill:
            (directory / "SkillXmlBase_JD.txt").write_text("Id\tSkillXmlID\tLoadTime\n9009\t9009\t6000\n")
    cell = pack("<IBBHH", 0, 1, 0, 250, 200)
    (tmp_path / "floor.poles").write_bytes(pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10, 3, 1) + cell * 3)
    (tmp_path / "frame.bin").write_bytes(b"synthetic")
    source = f"""
[scenario]
scene_players = true
{f"recovery_cast_fallback_ms = {fallback}" if fallback is not None else ""}
[scenario.inputs]
profession_cdn_root = "."
send_mask_file = "frame.bin"
[scenario.profiles.scene]
class_id = {SOURCE}
spawn = "cdn"
ground_poles = "floor.poles"
require_ground_contact = true
phoenix_readiness = true
"""
    if group:
        source += "phoenix_admission_roles = [1, 2, 3]\n" if named else "party_instance_size = 3\n"
    if safe:
        source += "safe_point_fallback = [0.75, 2.5, 0.25]\n"
    if restriction == "exit":
        source += f"exit_to = {DESTINATION}\n"
    if restriction == "duel":
        source += "duel = { confirm_seconds = 12, prepare_seconds = 3 }\n"
    source += f"""
[[scenario.profiles.extra_scene]]
class_id = {DESTINATION}
spawn = [0.25, 2.5, 0.25]
ground_poles = "floor.poles"
require_ground_contact = true
instance = 37
exit_to = {SOURCE}
"""
    path = tmp_path / "world.toml"
    path.write_text(source)
    scenario = resolve_scenario(ConfigFiles.load([path]))
    _, args = parse_options(
        [],
        database=":memory:",
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=True,
        scenario=scenario,
    )
    return game_options(args)


def ping(client):
    """Drain updates through the game's heartbeat reply.

    Args:
        client: Connected game client.
    """
    client.send(1)
    packets = {}
    for opcode, payload in pending_packets(client, 2):
        if opcode == 2:
            return packets
        packets[opcode] = payload


def request_stuck(case, client, role, scene, point, timers):
    """Select a saved character and expire the requested countdown.

    Args:
        case: Game fixture helpers.
        client: Connected game client.
        role: Character selected for recovery.
        scene: Expected restored map and instance.
        point: Expected starting location.
        timers: Controlled recovery timer.

    Returns:
        Whether a recovery timer was created.
    """
    case.take(client, 10003)
    client.send(11271, integer(1, role))
    case.take(client, 12354)
    config = {587: 0, 1492: 1, 1495: 15} if scene.duel is not None else None
    fixture.assert_game_config(case, client, config)
    assignment = case.take(client, 10954)
    case.take(client, 12507)
    assert (assignment[1], assignment[2]) == (scene.class_id, scene.instance)
    assert tuple(unpack("<f", assignment[field])[0] for field in (6, 7, 8)) == point
    client.send(10276, integer(1, 1))
    ping(client)
    client.send(12537, integer(1, 2))
    packets = ping(client)
    if not timers.called:
        assert 10639 not in packets
        return False
    assert dict(scalar_fields(packets[10639]))[1] == 900901
    timers.assert_called_once()
    delay, finish, arguments = timers.call_args.args
    assert delay == 6
    finish(*arguments)
    assert dict(scalar_fields(ping(client)[10937])) == {1: role, 2: 2, 3: 900901}
    return True


@pytest.mark.parametrize("named", [False, True], ids=["live", "named"])
def test_loaded_group_without_safe_returns_to_personal_origin(tmp_path, named):
    """A loaded group may recover to its origin even when no map has a Safe.

    Args:
        tmp_path: Private database and profile directory.
        named: Whether admission requires a fixed roster.
    """
    source, options = load_recovery_profile(tmp_path, safe=False, group=True, named=named)
    (room,) = options["extra_scenes"]
    assert source.recovery_point is None and room.recovery_point is None
    accounts = {f"user{i}": f"synthetic-room-recovery-only-placeholder-{i}" for i in range(3)}
    case = fixture.GlobalGameTest()
    with (
        LocalWorldServer(tmp_path / "roles.db", port=0, accounts=accounts) as web,
        GlobalGameServer(
            web,
            0,
            source,
            **(options | {"starting_stats": fixture.LAB_STARTING_STATS, "send_mask": fixture.SERVER_MASK}),
        ) as game,
        fixture.running_listeners(web, game),
        patch("pwm.game.global_game.Timer") as timers,
    ):
        web.game = game
        web.clock = lambda: 1000
        entries = tuple(
            (account, game.create_role(account, f"RoomRole{i}", {2: 0, 3: 1}, [])["id"])
            for i, account in enumerate(accounts)
        )
        with web.transaction(write=True) as db:
            party = local_party.create(db, entries[0][1])
            for _, role in entries[1:]:
                local_party.join(db, role, party)
        assert game.persist_phoenix_admission(entries, room, ready_deadline=1015)
        account, role = entries[0]
        with case.connect(game, case.ticket(web, accounts[account])[1]) as client:
            assert request_stuck(case, client, role, room, tuple(room.spawn), timers)
        saved = game.role(account, role)
        assert (saved["scene_class"], saved["scene_instance"], tuple(saved[axis] for axis in "xyz")) == (
            source.class_id,
            source.instance,
            tuple(source.spawn),
        )
        with web.transaction() as db:
            assert visits.current(db, role) is None
            assert all(visits.current(db, member) is not None for _, member in entries[1:])


@pytest.mark.parametrize("group", [False, True], ids=["readiness", "admission"])
@pytest.mark.parametrize("restriction", [None, "exit", "duel"], ids=["city", "independent-exit", "duel"])
def test_loaded_ready_source_preserves_public_recovery(tmp_path, group, restriction):
    """A readiness feature must not block recovery in its normal source city.

    Args:
        tmp_path: Private world database and profile input.
        group: Whether the ready check enables admission.
        restriction: Independent exit or duel conditions still exclude ordinary recovery.
    """
    source, options = load_recovery_profile(tmp_path, safe=True, group=group, restriction=restriction)
    case = fixture.GlobalGameTest()
    with (
        LocalWorldServer(tmp_path / "roles.db", port=0, accounts={"local": fixture.TEST_KEY}) as web,
        GlobalGameServer(
            web,
            0,
            source,
            **(options | {"starting_stats": fixture.LAB_STARTING_STATS, "send_mask": fixture.SERVER_MASK}),
        ) as game,
        fixture.running_listeners(web, game),
        patch("pwm.game.global_game.Timer") as timers,
    ):
        web.game = game
        role = game.create_role("local", "SourceRole", {2: 0, 3: 1}, [])["id"]
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            assert request_stuck(case, client, role, source, tuple(source.spawn), timers) is (restriction is None)
        point = source.recovery_point if restriction is None else tuple(source.spawn)
        assert tuple(game.role("local", role)[axis] for axis in "xyz") == point


@pytest.mark.parametrize("fallback", [None, 4321])
def test_group_recovery_without_points_still_requires_cast_time(tmp_path, fallback):
    """Preflight must report unavailable cast timing for a personal group return.

    Args:
        tmp_path: Private profile inputs.
        fallback: Optional configured duration for absent mounted timing.
    """
    scene, options = load_recovery_profile(tmp_path, safe=False, group=True, skill=False, fallback=fallback)
    assert options.get("recovery_cast_ms") == fallback
    assert any("SkillXmlBase 9009" in gap for gap in acceptance_gaps(scene, options)) is (fallback is None)
