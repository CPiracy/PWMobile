"""Exercise a neutral authored loot and copy route through in-process server operations."""

import struct
from functools import partial

from pwm.api.local_world import LocalWorldServer
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN, mission_stage
from pwm.game.global_game import GameHandler, GlobalGameServer, Scene, SceneNpc
from pwm.game.global_inventory import load_bag
from pwm.game.global_shop import SILVER_COIN, wallet_balance
from pwm.game.navigation import PoleGrid


def test_authored_loot_reward_and_copy_reentry_survive_restart(tmp_path, monkeypatch):
    """Reward an eligible defeat once, retain active copy progress, and return on victory.

    Args:
        tmp_path: Disposable directory for the local world database.
        monkeypatch: Deterministic cooldown clock for the in-process attacks.
    """
    source_id, copy_id, guide_id, loot_id, loot_actor, copy_actor, skill, reward = range(970401, 970409)
    loot_mission, copy_mission = 7301, 7302
    account = "synthetic"
    spawn, return_position = (0.25, 2.5, 0.25), (0.75, 2.5, 0.25)
    copy_spawn = (1.25, 2.5, 0.25)
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    grid = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 2.0, 0.5, 10.0, 4, 1) + cell * 4)
    source = Scene(
        source_id,
        spawn,
        ground=grid,
        require_ground_contact=True,
        npcs=(SceneNpc(guide_id, guide_id, spawn, 1, 0), SceneNpc(loot_actor, loot_id, return_position, 1, 2)),
    )
    room = Scene(
        copy_id,
        copy_spawn,
        ground=grid,
        require_ground_contact=True,
        exit_to=source_id,
        npcs=(SceneNpc(copy_actor, copy_actor, (1.75, 2.5, 0.25), 1, 2),),
    )
    contact = {"data_id": guide_id, "position": list(spawn), "radius": 1}
    quests = [
        {
            "mission_id": loot_mission,
            "scene_class": source_id,
            "npc": contact,
            "action": {"loot": {"npc_data_id": loot_id, "count": 1, "per_defeat": 1}},
            "experience": 7,
            "silver": 11,
            "items": [{"item_id": reward, "quantity": 1}],
        },
        {
            "mission_id": copy_mission,
            "scene_class": source_id,
            "npc": contact,
            "action": {
                "copy_scene": {
                    "scene_class": copy_id,
                    "min_level": 1,
                    "profession": 1,
                    "excluded_missions": [],
                    "defeat_targets": [copy_actor],
                    "return_position": list(return_position),
                }
            },
            "experience": 13,
            "silver": 17,
        },
    ]
    combat = {
        "attacks": [{"profession": 1, "skill_id": skill, "min_level": 1, "damage": 1, "radius": 1, "cooldown_ms": 1}],
        "targets": [
            {"scene_class": source_id, "server_id": loot_actor, "hp": 1, "requires_mission": loot_mission},
            {"scene_class": copy_id, "server_id": copy_actor, "hp": 2, "requires_mission": copy_mission},
        ],
    }
    start_world = partial(LocalWorldServer, tmp_path / "synthetic.db", port=0, accounts={account: "x" * 32})
    start_game = partial(
        GlobalGameServer,
        port=0,
        scene=source,
        extra_scenes=(room,),
        send_mask=b"synthetic",
        quest=quests,
        bag={"slots": 2, "items": {str(reward): {"max_stack": 5, "bound": True}}},
        combat=combat,
        starting_stats={"1:0": {"max_hp": 100, "max_mp": 50, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}},
    )
    now = 1_000_000_000
    monkeypatch.setattr("pwm.game.global_game.time_ns", lambda: now)
    with start_world() as world, start_game(world) as game:
        role = game.create_role(account, "SyntheticRoute", {2: 0, 3: 1}, [])["id"]
        loot, copy = (game.missions[key] for key in (loot_mission, copy_mission))
        with world.transaction() as database:
            initial_silver = wallet_balance(database, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN])
        assert game.change_mission(account, role, copy, commit=False) is None
        assert game.attack(account, role, source, skill, loot_actor) is None
        assert game.change_mission(account, role, loot, commit=False) is True
        assert game.attack(account, role, source, skill, loot_actor) is not None
        now += 1_000_000_000
        assert game.attack(account, role, source, skill, loot_actor) is None
        with world.transaction() as database:
            assert mission_stage(database, role, loot_mission) == COMPLETED
            assert not load_bag(database, role)
        assert game.change_mission(account, role, loot, commit=True) is not None
        assert game.change_mission(account, role, loot, commit=True) is None
        with world.transaction() as database:
            assert mission_stage(database, role, loot_mission) == TURNED_IN
            assert [(item.item_id, item.quantity) for item in load_bag(database, role).values()] == [(reward, 1)]

        handler = object.__new__(GameHandler)
        handler.server, handler.scene = game, source
        handler.account, handler.role_id = world.accounts[account], role
        handler.practice_aircraft = handler.copy_victory = None
        transitions = []

        def enter_scene(saved, *, destination, entry_position=None, **options):
            """Persist an admitted transition without delivering client messages.

            Args:
                saved: Role state validated by the request handler.
                destination: Configured destination scene.
                entry_position: Optional checked return coordinates.
                **options: Mission entry or leave information from the handler.
            """
            game.persist_scene_entry(
                account,
                saved,
                destination,
                position=entry_position or destination.spawn,
                explicit_leave=options.get("explicit_leave", False),
            )
            handler.scene = destination
            transitions.append(options)

        handler.enter_scene = enter_scene
        handler.enter_mission_copy_scene(copy_mission)
        assert not transitions
        assert game.change_mission(account, role, copy, commit=False) is True
        handler.enter_mission_copy_scene(copy_mission)
        assert game.role(account, role)["scene_class"] == copy_id
        handler.leave_scene()
        assert transitions[-1]["waiting_missions"] == (copy_mission,)
        saved = game.role(account, role)
        assert saved["scene_class"] == source_id
        assert tuple(saved[axis] for axis in "xyz") == return_position
        handler.enter_mission_copy_scene(copy_mission)
        assert game.role(account, role)["scene_class"] == copy_id
        now += 1_000_000_000
        assert game.attack(account, role, room, skill, copy_actor) is not None
        with world.transaction() as database:
            assert game.target_health(database, role, room)[copy_actor] == 1
            assert mission_stage(database, role, copy_mission) == ACCEPTED

    with start_world() as world, start_game(world) as game:
        copy = game.missions[copy_mission]
        saved = game.role(account, role)
        assert (saved["scene_class"], saved["scene_instance"]) == (copy_id, room.instance)
        assert tuple(saved[axis] for axis in "xyz") == copy_spawn
        with world.transaction() as database:
            assert game.target_health(database, role, room)[copy_actor] == 1
            assert mission_stage(database, role, copy_mission) == ACCEPTED
        now += 1_000_000_000
        assert game.attack(account, role, room, skill, copy_actor) is not None
        saved = game.role(account, role)
        assert (saved["scene_class"], saved["scene_instance"]) == (source_id, source.instance)
        assert tuple(saved[axis] for axis in "xyz") == return_position
        assert game.attack(account, role, room, skill, copy_actor) is None
        assert game.change_mission(account, role, copy, commit=True) is not None
        assert game.change_mission(account, role, copy, commit=True) is None
        assert game.change_mission(account, role, copy, commit=False) is None
        assert game.role(account, role)["experience"] == 20
        with world.transaction() as database:
            assert mission_stage(database, role, loot_mission) == TURNED_IN
            assert mission_stage(database, role, copy_mission) == TURNED_IN
            assert [(item.item_id, item.quantity) for item in load_bag(database, role).values()] == [(reward, 1)]
            assert wallet_balance(database, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN]) == initial_silver + 28
