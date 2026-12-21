"""Run explicitly against a local four-city acceptance profile and disposable accounts."""

import math
import os
import struct
from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from pathlib import Path
from time import monotonic, sleep

import pytest
import test_global_game as fixture
from acceptance_clock import AcceptanceClock
from loopback_client import integer, pending_packets, position, text
from protocol.fixture_fields import scalar_fields

from pwm.api.local_world import LocalWorldServer
from pwm.config.acceptance import acceptance_gaps
from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options, world_options
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_missions import parse_missions
from pwm.runtime import _reserve_worker


def entry_updates(client, command):
    """Read matching entry updates under one deadline.

    Args:
        client: Connected loopback client.
        command: Required update number.

    Yields:
        Scalar fields of each matching update.
    """
    for opcode, payload in pending_packets(client, command):
        assert opcode != 11370, "Unexpected introduction"
        assert opcode != 10049, "Server corrected a validated walking step"
        if opcode == command:
            yield scalar_fields(payload)


def check_vitals(client, role, stats):
    """Validate the first health or mana snapshot after partial role updates.

    Args:
        client: Connected loopback client.
        role: Expected role ID.
        stats: Configured maximum and initial values.
    """
    for fields in entry_updates(client, 12432):
        attributes = dict(fields)
        assert attributes[1] == role
        if {2, 3, 5, 6}.intersection(attributes):
            assert attributes[2] == stats.get("hp", stats["max_hp"]), role
            assert attributes[5] == stats["max_hp"], role
            assert attributes[3] == attributes[6] == stats["max_mp"], role
            return


def wait_for(client, command, *, repeated=False):
    """Read through background updates while checking movement and entry.

    Args:
        client: Connected loopback client for the selected character.
        command: Expected server command.
        repeated: Preserve ordered fields for collections with repeated entries.

    Returns:
        The decoded field list or mapping for the expected command.

    Raises:
        AssertionError: The connection closes or a correction or repeated intro arrives.
        TimeoutError: Background traffic outlasts the response budget.
    """
    fields = next(entry_updates(client, command))
    return list(fields) if repeated else dict(fields)


def walk_to_guide(client, scene, mission):
    """Follow both starter objectives at walking speed on the nearest continuous surface."""
    last = scene.spawn
    for target in (mission.action.position, mission.turn_in_npc.area.position):
        start = last
        steps = math.ceil(math.dist(start, target) / 0.29)
        for step in range(1, steps + 1):
            x, y, z = (a + (b - a) * step / steps for a, b in zip(start, target, strict=True))
            heights = scene.ground.surfaces_at(x, z)
            point = (x, min(heights, key=lambda height: abs(height - y)), z)
            assert scene.accepts_move(last, point), (scene.class_id, last, point)
            sleep(0.1)
            client.send(13032, position(point))
            last = point
    return last


@pytest.mark.parametrize("interrupt", [False, True], ids=["direct", "restart_at_guide"])
def test_starter_routes_after_restart(tmp_path, interrupt):
    """Check both models per profession, turn in once and resume on one persistent database.

    Args:
        tmp_path: Private directory for the acceptance database.
        interrupt: Restart before turn-in instead of testing extra reconnect rounds.
    """
    clock = AcceptanceClock()
    rounds = int(os.environ.get("PWM_ACCEPTANCE_RECONNECT_ROUNDS", "0"))
    interval = int(os.environ.get("PWM_ACCEPTANCE_RECONNECT_SECONDS", "180"))
    if rounds < 0 or interval <= 0:
        pytest.fail("Use non-negative reconnect rounds and a positive interval in seconds")
    paths = os.environ["PWM_ACCEPTANCE_PROFILE"].split(os.pathsep)
    files = ConfigFiles.load([Path(path).resolve() for path in paths])
    _, args = parse_options(
        [],
        database=":memory:",
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=True,
        scenario=resolve_scenario(files),
    )
    lab_args = Namespace(**(vars(args) | {"accounts_file": None, "tls_cert": None, "tls_key": None}))
    world = world_options(lab_args)
    primary, options = game_options(args)
    assert not acceptance_gaps(primary, options, economy=files.model.economy)
    scenes = {job: scene for scene in (primary, *options["extra_scenes"]) for job in scene.start_professions}
    assert sorted(scenes) == list(range(15))
    assert len({scene.class_id for scene in scenes.values()}) == 4
    missions = parse_missions(options["quest"])
    models = [(job, sex) for job in scenes for sex in (0, 1)]
    allowed = options.get("creation_models", set(models))
    assert {job for job, _ in allowed} == set(scenes)
    accounts = {f"role{job}x{sex}": f"local-role-acceptance-profile-{job}-{sex}-synthetic" for job, sex in models}
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "starts.sqlite3"

    def start_game(web, *, startup_database):
        """Apply the assembled profile in the same transaction as the account upgrade."""
        return GlobalGameServer(
            web, 0, primary, startup_database=startup_database, **(options | {"send_mask": fixture.SERVER_MASK})
        )

    @contextmanager
    def serve():
        """Exercise the integrated launcher lifecycle including database disposal."""
        with ExitStack() as stack:
            start_web, start_tcp = _reserve_worker(stack), _reserve_worker(stack)
            web = stack.enter_context(
                LocalWorldServer(
                    case.database,
                    port=0,
                    settings=files.model,
                    start_game=start_game,
                    **(world | {"accounts": accounts}),
                )
            )
            assert web.party_follow == args.party_follow
            assert web.settings.game == files.model.game
            game = stack.enter_context(web.game)
            web.clock = clock
            start_web(web)
            start_tcp(game)
            yield web, game

    def create_and_walk(model):
        """Verify the initial model, area, intro and the first mission on the same connection."""
        job, sex = model
        account = f"role{job}x{sex}"
        key = f"{job}:{sex}"
        scene = scenes[job]
        (mission,) = (m for m in missions.values() if job in m.start_professions)
        with case.connect(game, case.ticket(web, accounts[account])[1]) as client:
            case.take(client, 10003)
            name = f"Trial{chr(65 + job)}{chr(65 + sex)}"
            if model not in allowed:
                client.send(10004, text(1, name) + integer(2, sex) + integer(3, job))
                assert case.take(client, 10005)[1] == 1
                return None
            role = case.create(client, name, profession=job, sex=sex)
            case.assert_mission_entry(case.take(client, 10482)[1], mission.mission_id, 1)
            case.take(client, 11827)
            config = case.take(client, 12035)
            assert config.get(801) == config.get(803) == 1
            if options.get("practice"):
                assert wait_for(client, 11515) == {}
            packet = wait_for(client, 10954)
            assert packet[1] == scene.class_id and math.dist(coordinates(packet), scene.spawn) < 0.001
            player = case.take(client, 12507)
            assert dict(scalar_fields(player[1]))[2] == scene.player_data_ids[key]
            assert case.take(client, 11370)[1] == scene.intro_cutscene
            client.send(10276, integer(1, 1))
            client.send(11841, integer(1, scene.intro_cutscene))
            wardrobe = wait_for(client, 10431, repeated=True)
            assert wardrobe == [(2, 2**64 - 1)] * 9 + [(3, 0)] * 9, key
            check_vitals(client, role, options["starting_stats"][key])
            point = walk_to_guide(client, scene, mission)
            if interrupt:
                client.send(1)
                wait_for(client, 2)
            else:
                turn_in(client, mission.mission_id, key)
            record = game.role(account, role)
            assert record["max_hp"] == options["starting_stats"][key]["max_hp"]
            saved = tuple(record[k] for k in "xyz")
            assert math.dist(saved, point) < 0.001, key
            return account, role, scene.class_id, saved, mission.mission_id, key

    def turn_in(client, mission_id, key):
        """Require one success and one refusal for the same starter."""
        for success in (1, 0):
            client.send(12895, integer(1, mission_id))
            assert wait_for(client, 12550) == {1: mission_id, 2: success}, key

    def coordinates(packet):
        """Read the scene assignment in XYZ order."""
        return tuple(struct.unpack("<f", packet[i])[0] for i in (6, 7, 8))

    def reconnect(state, *, at_guide=False):
        """Require the saved position and reject duplicate quest rewards after restart."""
        account, role, expected, saved, mission_id, key = state
        with case.connect(game, case.ticket(web, accounts[account])[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            packet = wait_for(client, 10954)
            assert packet[1] == expected and math.dist(coordinates(packet), saved) < 0.001, account
            client.send(10276, integer(1, 1))
            check_vitals(client, role, options["starting_stats"][key])
            if at_guide:
                entries = wait_for(client, 11306, repeated=True)
                ready = [
                    entry for field, entry in entries if field == 1 and dict(scalar_fields(entry))[1] == mission_id
                ]
                assert len(ready) == 1, key
                case.assert_mission_entry(ready[0], mission_id, 2)
                turn_in(client, mission_id, key)
            else:
                client.send(12895, integer(1, mission_id))
                assert wait_for(client, 12550) == {1: mission_id, 2: 0}
            if missions[mission_id].experience and not options.get("progression"):
                assert game.role(account, role)["experience"] == missions[mission_id].experience, key

    with serve() as (web, game), ThreadPoolExecutor(12) as pool:
        states = [state for state in pool.map(create_and_walk, models) if state is not None]
        assert len(states) == len(allowed)
        if not interrupt and rounds:
            start = clock()
            measured = monotonic()
            for cycle in range(1, rounds + 1):
                clock.until(start + cycle * interval)
                shift = cycle % len(states)
                list(pool.map(reconnect, states[shift:] + states[:shift]))
                print(
                    f"Reconnect {cycle}/{rounds} at world +{clock() - start:.1f}s, elapsed {monotonic() - measured:.1f}s",
                    flush=True,
                )
    if interrupt:
        with serve() as (web, game), ThreadPoolExecutor(12) as pool:
            list(pool.map(lambda state: reconnect(state, at_guide=True), states))
    with serve() as (web, game), ThreadPoolExecutor(12) as pool:
        list(pool.map(reconnect, states))
