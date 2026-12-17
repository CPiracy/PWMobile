"""Launch a six-document world from the installed command outside the package."""

import json
import os
import socket
import subprocess
import sys
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from urllib.request import urlopen

import pytest

from pwm.config.documents import ConfigFiles

DOCUMENTS = {
    "server": """[server]
database = "first.db" # relative to this document
api_port = 0
game_port = 0
cdn_port = 0
cdn_root = "assets"
allow_registration = true

[scenario]
scene_players = true

[scenario.inputs]
send_mask_file = "mask.bin"
bag_data = "tables"

[scenario.profiles.scene]
class_id = 11
spawn = [1, 2, 3]
npcs = [{server_id=17, data_id=21, position=[1,2,3], level=1, force=0}]

[scenario.profiles.bag]
slots = 3
items.9.bound = false
items.10.bound = true
""",
    "game": "game.ground_seconds = 123 # seconds\n",
    "economy": "economy.silver_per_ingot = 6000 # market\n",
    "loot": """[loot.21]
items = [{id=9, quantity=1}] # Ore

[scenario.profiles.combat]
attacks = [{profession=1, skill_id=7, min_level=1, damage=3, radius=4, cooldown_ms=1}]
targets = [{scene_class=11, server_id=17, hp=3, shared_respawn_ms=500}]
""",
    "craft": """[craft.combine.2]
items = [{id=10, quantity=1}] # Bar

[scenario.profiles.item_combine.2]
material = 9
quantity = 3
""",
    "events": """[events.9]
start = "2026-12-01T04:00:00+03:00"
end = "2026-12-30T04:00:00+03:00"
limit = 1
materials = [{id=9, quantity=2}]
[[events.9.rewards]]
items = [{id=10, quantity=1}]
""",
}


def launch(directory, paths):
    """Wait for all three addresses, probe each listener and reap the child on failure."""
    executable = Path(sys.executable).with_name("pwm.exe" if os.name == "nt" else "pwm")
    command = [executable]
    for path in paths:
        command.extend(["--config", path.relative_to(directory)])
    env = os.environ.copy()
    env.pop("PWM_LAB_ACCESS_KEY", None)
    env.pop("PYTHONPATH", None)
    with subprocess.Popen(command, cwd=directory, env=env, stdout=subprocess.PIPE, text=True) as process:
        ready = Queue()

        def read_addresses():
            """Read the three startup lines without blocking the test on a failed launch."""
            ready.put([process.stdout.readline().strip() for _ in range(3)])

        try:
            Thread(target=read_addresses, daemon=True).start()
            try:
                cdn, api, game = ready.get(timeout=30)
            except Empty:
                pytest.fail(f"Timed out waiting for pwm listeners, exit status {process.poll()}")
            assert cdn and api and game, f"Missing pwm listeners: {cdn, api, game}. See captured stderr."
            assert cdn.startswith("http://localhost:") and api.startswith("http://localhost:")
            assert game.startswith("tcp://127.0.0.1:")
            with urlopen(f"{api}/bootstrap", timeout=5) as response:
                assert json.load(response)["world"] == "lab"
            with urlopen(f"{cdn}/version", timeout=5) as response:
                assert response.read() == b"ok"
            with socket.create_connection(("127.0.0.1", int(game.rsplit(":", 1)[1])), timeout=5):
                pass
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()


def test_installed_world_after_edits(tmp_path):
    """Edit a running preset offline and reload its files in reverse order."""
    world = tmp_path / "test world"
    tables = world / "tables"
    tables.mkdir(parents=True)
    (tables / "CommonItem_JD.txt").write_text(
        "Id\tMaxStackSize\tBindType\tCanUse\tMinLevelRequire\tMaxLevelRequire\t"
        "NeedXiuZhenLv\tIsSeasonLimit\tProfessionRequire\tSexReq\tDecomposeId\n"
        "9\t10\t0\t0\t1\t999\t-1\t0\t-1\t-1\t-1\n"
        "10\t10\t1\t0\t1\t999\t-1\t0\t-1\t-1\t-1\n"
    )
    (tables / "UsableItem_JD.txt").write_text(
        "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\n"
    )
    (world / "mask.bin").write_bytes(b"synthetic")
    (world / "assets").mkdir()
    (world / "assets/version").write_bytes(b"ok")
    paths = [world / f"{section}.toml" for section in DOCUMENTS]
    for path in paths:
        path.write_bytes(DOCUMENTS[path.stem].encode())
    launch(tmp_path, paths)
    assert (world / "first.db").stat().st_size > 0
    files = ConfigFiles.load(paths)
    files.model.server.database = "second.db"
    files.model.game.ground_seconds = 124
    files.model.economy.silver_per_ingot = 6025
    files.model.loot[21].items[0].quantity = 2
    files.model.scenario.profiles.item_combine["2"].quantity = 2
    files.model.events[9].limit = 2
    files.save()
    for path in paths:
        before = DOCUMENTS[path.stem].splitlines()
        after = path.read_text().splitlines()
        assert sum(old != new for old, new in zip(before, after, strict=True)) == 1, path.name
    assert ConfigFiles.load(reversed(paths)).model == files.model
    launch(tmp_path, reversed(paths))
    assert (world / "second.db").stat().st_size > 0
