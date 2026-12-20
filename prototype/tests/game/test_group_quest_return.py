"""Exercise quest victories inside an admitted group room."""

from dataclasses import replace
from functools import partial
from struct import pack

import pytest
import test_global_game as fixture
import test_phoenix_deadline

from pwm.api.local_world import LocalWorldServer
from pwm.db import roles, visits
from pwm.db.missions import mission_stage
from pwm.game import local_party
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_missions import COMPLETED
from pwm.game.global_phoenix import DESTINATION, SOURCE
from pwm.game.navigation import PoleGrid


@pytest.mark.parametrize("changed_origin", [False, True])
def test_quest_victory_keeps_group_return_point_consistent(tmp_path, changed_origin):
    """Keep the personal visit valid when a quest objective completes inside its shared room."""
    accounts = fixture.ACCOUNTS | {"third": "third-group-quest-origin-fixture-key"}
    entries = tuple(zip(accounts, range(1, 4), strict=True))
    account, role = entries[0]
    cell = pack("<IBBHH", 0, 1, 0, 250, 200)
    ground = PoleGrid(pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1) + cell * 3)
    origin, quest_return = (1.25, 2.5, 0.25), (0.375, 2.5, 0.25)
    source = Scene(
        SOURCE,
        (0.25, 2.5, 0.25),
        instance=2,
        ground=ground,
        require_ground_contact=True,
        phoenix_readiness=True,
        party_instance_size=3,
    )
    template, combat = test_phoenix_deadline.PhoenixDeadlineTest.timed_room()
    quest_id, target = 7062, 9213
    room = replace(
        template,
        spawn=(0.75, 2.5, 0.25),
        ground=ground,
        require_ground_contact=True,
        npcs=(replace(template.npcs[0], position=(0.75, 2.5, 0.25)), SceneNpc(target, 9214, (0.75, 2.5, 0.25), 1, 2)),
    )
    combat = combat | {
        "targets": [
            *combat["targets"],
            {"scene_class": DESTINATION, "server_id": target, "hp": 1, "requires_mission": quest_id},
        ]
    }
    quest = {
        "mission_id": quest_id,
        "scene_class": SOURCE,
        "npc": {"data_id": 5657, "position": list(origin), "radius": 1},
        "action": {
            "copy_scene": {
                "scene_class": DESTINATION,
                "profession": 1,
                "min_level": 1,
                "excluded_missions": [],
                "defeat_targets": [target],
                "return_position": list(quest_return),
            }
        },
    }
    launch = partial(
        GlobalGameServer,
        port=0,
        scene=source,
        extra_scenes=(room,),
        combat=combat,
        quest=quest,
        send_mask=fixture.SERVER_MASK,
        scene_players=True,
        starting_stats=fixture.LAB_STARTING_STATS,
    )
    server = partial(LocalWorldServer, tmp_path / "quest-visit.db", port=0, accounts=accounts)
    with server() as web, launch(web) as game:
        web.clock = lambda: 1000
        for member_account, member in entries:
            assert game.create_role(member_account, f"Visitor{member}", {2: 0, 3: 1}, [])["id"] == member
        with web.transaction(write=True) as db:
            party = local_party.create(db, role)
            for _, member in entries[1:]:
                local_party.join(db, member, party)
            assert roles.update_role_position(db, account, role, origin, source, source.ground_profile) == 1
        assert game.change_mission(account, role, game.missions[quest_id], commit=False) is True
        assert game.persist_phoenix_admission(entries, room, ready_deadline=1050)
        with web.transaction() as db:
            admission = dict(visits.current(db, role))

    current = replace(source, instance=1) if changed_origin else source
    with server() as web, launch(web, scene=current) as game:
        web.clock = lambda: 1020
        assert game.restore_group_visit(account, game.role(account, role))["scene_instance"] == room.instance
        scene = game.visit_room(room.instance, room.copy_deadline)
        assert game.attack(account, role, scene, 9212, target) is not None
        saved = game.role(account, role)
        with web.transaction() as db:
            assert mission_stage(db, role, quest_id) == COMPLETED
            assert dict(visits.current(db, role)) == admission
            assert (saved["scene_class"], saved["scene_instance"]) == (DESTINATION, room.instance)
        assert game.restore_group_visit(account, saved)["scene_instance"] == room.instance
        web.clock = lambda: room.copy_deadline + 1
        restored = game.restore_group_visit(account, saved)
        if changed_origin:
            assert restored is None
            with web.transaction() as db:
                assert dict(visits.current(db, role)) == admission
        else:
            assert (restored["scene_class"], restored["scene_instance"]) == (SOURCE, source.instance)
            assert tuple(restored[axis] for axis in "xyz") == origin
            with web.transaction() as db:
                assert visits.current(db, role) is None
