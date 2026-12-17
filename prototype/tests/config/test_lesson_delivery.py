"""Keep tutorial and tournament receipts atomic with configured mail."""

import struct
from contextlib import closing

import pytest
import test_global_game as fixture

from pwm.config.documents import ConfigFiles
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_mail import MAIL_UPDATE
from pwm.game.navigation import PoleGrid
from pwm.protocol.global_wire import integer


@pytest.mark.parametrize("policy", ["mail", "bag_or_mail"])
def test_lesson_and_lottery(tmp_path, policy):
    """Retry a failed tutorial receipt and deliver each reward exactly once."""
    config = tmp_path / "policy.toml"
    config.write_text(f'economy.delivery.reward = "{policy}"')
    settings = ConfigFiles.load([config]).model
    lottery = {"scene_class": 11, "radius": 2, "stone_id": 6006}

    def configured(world, *args, **kwargs):
        """Start the game with the configured reward policy."""
        world.settings = settings
        return GlobalGameServer(world, *args, tournament_lottery=lottery, **kwargs)

    harness = fixture.GlobalGameTest()
    harness.database = tmp_path / "game.sqlite3"
    spawn = (0.25, 2.5, 0.25)
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    floor = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 10.0, 2, 1) + cell * 2)
    scene = Scene(
        11,
        spawn,
        ground=floor,
        require_ground_contact=True,
        npcs=(SceneNpc(2003417, 3417, spawn, 1, 0),),
        practice_flight={"aircraft_id": 53, "profession": 4, "tutorial_reward": {"mission_id": 697, "item_id": 20237}},
    )
    bag = {"slots": 1, "items": {str(k): {"max_stack": 1, "bound": True} for k in (20237, 6006, 101)}}
    quest = {
        "mission_id": 697,
        "scene_class": 11,
        "npc": {"data_id": 5657, "position": list(spawn), "radius": 3},
        "action": {"position": list(spawn), "radius": 2},
    }
    with (
        harness.serve(
            scene,
            game_factory=configured,
            bag=bag,
            quest=quest,
            starting_stats={"4:0": fixture.LAB_STARTING_STATS["1:0"]},
        ) as (web, game),
        harness.connect(game, harness.ticket(web, fixture.TEST_KEY)[1]) as client,
        closing(web.connect()) as db,
    ):

        def collect():
            """Read the current batch of notifications."""
            client.send(1)
            events = []
            while (packet := client.receive()) != (2, b""):
                assert packet is not None
                if packet[0] == 1:
                    client.send(2)
                events.append(packet[0])
            return events

        harness.take(client, 10003)
        role = harness.create(client, "FlightLesson", profession=4)
        harness.read_scene(client, role, config={587: 0, 2147: 1})
        client.send(10276, integer(1, 1))
        collect()
        if policy == "bag_or_mail":
            assert game.grant_item("local", role, 101, 1)
        client.send(12926)
        assert MAIL_UPDATE not in collect()
        db.execute("INSERT INTO global_missions(character_id, mission_id, stage) VALUES(?, 697, 3)", (role,))
        db.execute("""CREATE TRIGGER skip_flight_reward BEFORE INSERT ON global_flight_tutorial_claims
                    BEGIN SELECT RAISE(IGNORE); END""")
        db.commit()
        client.send(12926)
        assert MAIL_UPDATE not in collect()
        assert not db.execute("SELECT item_id FROM global_mail").fetchall()
        db.execute("DROP TRIGGER skip_flight_reward")
        for expected in [2, 0]:
            client.send(12926)
            client.send(12993, fixture.example_body(12993, "claim"))
            assert collect().count(MAIL_UPDATE) == expected
        rows = db.execute("SELECT item_id,quantity,bound FROM global_mail ORDER BY item_id")
        assert list(map(tuple, rows)) == [(6006, 1, 1), (20237, 1, 1)]
        assert db.execute("SELECT COUNT(*) FROM global_bag").fetchone()[0] == (policy == "bag_or_mail")
