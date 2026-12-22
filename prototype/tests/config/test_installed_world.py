"""Launch a six-document world from the installed command outside the package."""

import json
import socket
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from pwm.config.documents import ConfigFiles

WORLD_LIST = (
    b"\xef\xbb\xbf[serverlist]\r\n"
    b"1\t9999\tLocal\tloopback\t1234\t2\t0\r\n"
    b"2\t1111\tOther\tloopback\t1235\t2\t0\r\n"
    b"[testlist]\r\n1\t9999\tTest\tloopback\t1236\t2\t0\r\n"
)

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


def probe(installed_world, paths, code):
    """Check all three listeners with the same files the editor reads.

    Args:
        installed_world: Launch the installed pwm command and return listening URLs.
        code: Expected status digit in the local listing.
        paths: TOML files passed to the command in this order.
    """
    with installed_world(paths, listeners=3) as (cdn, api, game):
        assert cdn.startswith("http://localhost:") and api.startswith("http://localhost:")
        assert game.startswith("tcp://127.0.0.1:")
        with urlopen(f"{api}/bootstrap", timeout=5) as response:
            assert json.load(response)["world"] == "lab"
        with urlopen(f"{cdn}/version", timeout=5) as response:
            assert response.read() == b"ok"
        with urlopen(f"{cdn}/1799/conf/serverlist/Android_HW.txt", timeout=5) as response:
            assert response.read() == WORLD_LIST.replace(
                b"Local\tloopback\t1234\t2", f"Local\tloopback\t1234\t{code}".encode()
            )
        with socket.create_connection(("127.0.0.1", int(game.rsplit(":", 1)[1])), timeout=5):
            pass


@pytest.mark.parametrize("status, code", [(None, 2), ("unlabeled", 0), ("smooth", 1), ("full", 2), ("offline", 3)])
def test_installed_world_after_edits(tmp_path, installed_world, status, code):
    """Edit a running preset offline and reload its files in reverse order.

    Args:
        tmp_path: Temporary working directory for one isolated world.
        status: Optional manual listing choice.
        code: Expected display digit.
        installed_world: Launch the installed command outside its source directory.
    """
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
    lists = world / "assets/1799/conf/serverlist"
    lists.mkdir(parents=True)
    (lists / "Android_HW.txt").write_bytes(WORLD_LIST)
    (world / "assets/version").write_bytes(b"ok")
    paths = [world / f"{section}.toml" for section in DOCUMENTS]
    documents = DOCUMENTS.copy()
    if status:
        documents["server"] = documents["server"].replace("[server]", f'[server]\nworld_status = "{status}"')
    for path in paths:
        path.write_bytes(documents[path.stem].encode())
    probe(installed_world, paths, code)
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
        before = documents[path.stem].splitlines()
        after = path.read_text().splitlines()
        assert sum(old != new for old, new in zip(before, after, strict=True)) == 1, path.name
    assert ConfigFiles.load(reversed(paths)).model == files.model
    probe(installed_world, reversed(paths), code)
    assert (world / "second.db").stat().st_size > 0


def test_first_registration_is_scoped_to_one_installed_command(tmp_path, installed_world):
    """Start a new API-only world and reopen it with registration closed.

    Args:
        tmp_path: Isolated directory containing the TOML file and database.
        installed_world: Launch the installed command with a temporary override.
    """
    config = tmp_path / "local.toml"
    original = b'[server]\ndatabase="data.db"\napi_port=0\nallow_registration=false\n'
    config.write_bytes(original)
    account = json.dumps({"account_id": "explorer", "password": "winter-at-the-harbor"}).encode()
    headers = {"Content-Type": "application/json"}
    with installed_world([config], listeners=1, options=["--allow-registration"]) as (api,):
        with urlopen(Request(f"{api}/accounts", account, headers), timeout=5) as response:
            assert response.status == 201
    assert config.read_bytes() == original
    with installed_world([config], listeners=1) as (api,):
        with urlopen(f"{api}/bootstrap", timeout=5) as response:
            assert json.load(response)["world"] == "lab"
        with pytest.raises(HTTPError) as failure:
            urlopen(Request(f"{api}/accounts", account, headers), timeout=5)
        with failure.value as response:
            assert response.code == 404
    assert config.read_bytes() == original


def test_synthetic_acceptance_profile_starts_authenticated_market(tmp_path, installed_world):
    """Start the published examples through the full startup acceptance gate.

    Args:
        tmp_path: Disposable accounts, launcher settings and database directory.
        installed_world: Factory for the ordinary installed command.
    """
    from pathlib import Path
    from shutil import copyfile

    tests_root = Path(__file__).resolve().parents[1]
    fixtures_root = tests_root.parent if tests_root.name == "tests" else tests_root
    examples = fixtures_root / "config/examples"
    profiles = [tmp_path / name for name in ("virtual-trade-test.toml", "synthetic-acceptance-test.toml")]
    for path in profiles:
        copyfile(examples / path.name, path)
    key = "synthetic-acceptance-account-access-key"
    (tmp_path / "accounts.json").write_text(json.dumps({"synthetic": key}))
    (tmp_path / "mask.bin").write_bytes(b"synthetic")
    local = tmp_path / "local.toml"
    local.write_text(
        '[server]\ndatabase="world.db"\napi_port=0\nrequire_acceptance_profile=true\n'
        '[scenario.inputs]\naccounts_file="accounts.json"\nsend_mask_file="mask.bin"\n'
    )
    route = "/world/system-market"
    with installed_world([*profiles, local]) as (api, game):
        assert api.startswith("http://localhost:") and game.startswith("tcp://127.0.0.1:")
        with pytest.raises(HTTPError) as failure:
            urlopen(f"{api}{route}", timeout=5)
        with failure.value as response:
            assert response.code == 401
            assert json.load(response) == {"error": "session_required"}
        with pytest.raises(HTTPError) as failure:
            urlopen(Request(f"{api}/session", headers={"Authorization": "Bearer wrong-key"}, method="POST"), timeout=5)
        with failure.value as response:
            assert response.code == 401
            assert json.load(response) == {"error": "invalid_access_key"}
        with urlopen(
            Request(f"{api}/session", headers={"Authorization": f"Bearer {key}"}, method="POST"), timeout=5
        ) as response:
            assert response.status == 201
            token = json.load(response)["token"]
            assert token.startswith("synthetic.")
        headers = {"Authorization": f"Bearer {token}"}
        with urlopen(Request(f"{api}{route}", headers=headers), timeout=5) as response:
            assert response.status == 200
            assert json.load(response) == {
                "page_size": 2,
                "categories": [{"name": "stocked", "page_count": 2}, {"name": "empty", "page_count": 0}],
            }
        with urlopen(Request(f"{api}{route}?category=stocked&page=2", headers=headers), timeout=5) as response:
            assert response.status == 200
            assert json.load(response) == {"category": "stocked", "page": 2, "page_count": 2, "items": [9102]}
        with socket.create_connection(("127.0.0.1", int(game.rsplit(":", 1)[1])), timeout=5):
            pass
    assert (tmp_path / "world.db").stat().st_size > 0
