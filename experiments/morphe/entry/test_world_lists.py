"""Check the two world-list routes using the local client exercise."""

from pathlib import Path
from threading import Thread
from urllib.request import urlopen

import pytest
from lesson import world_files
from pwm.cdn.server import ResourceServer


def test_local_lists(tmp_path):
    template = Path(__file__).resolve().parents[2] / "global-local-world-list.txt"
    files = world_files(template, tmp_path)
    with ResourceServer(("127.0.0.1", 0), "127.0.0.1", [], files) as server:
        worker = Thread(target=server.serve_forever)
        worker.start()
        try:
            root = f"http://127.0.0.1:{server.server_port}/pwm-res-v01/1799/conf/serverlist"
            with urlopen(f"{root}/Android_ZS.txt", timeout=3) as reply:
                text = reply.read().decode()
                assert text.count("127.0.0.1\t19546") == 2
                assert "[openlanguage]" in text
            with urlopen(f"{root}/NewServerList_ZS.txt", timeout=3) as reply:
                assert reply.status == 200 and not reply.read()
        finally:
            server.shutdown()
            worker.join()


def test_world_list_optional(tmp_path):
    assert world_files(None, tmp_path) == []
    template = tmp_path / "invalid.txt"
    template.write_text("No local world", encoding="utf-8")
    with pytest.raises(ValueError):
        world_files(template, tmp_path)
