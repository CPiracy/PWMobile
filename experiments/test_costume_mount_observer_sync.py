"""Check that mount updates do not desynchronize a visible body costume."""

from dataclasses import replace
from functools import partial
import unittest

from pwm.game.global_game import GlobalGameServer, Scene
from pwm.game.global_inventory import BagItem
import test_global_game as fixture
from test_global_game import ACCOUNTS, TEST_KEY, integer, scalar_fields


class CostumeMountObserverSyncTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    flush_commands = fixture.GlobalGameTest.flush_commands

    def test_costume_and_mount_snapshots_stay_aligned_for_owner_and_observer(self):
        """Keep costume and mount changes independent when the viewer changes rooms."""
        mount_fashion, mount_id = 91, 14
        first_costume, second_costume = (950011, 950012)
        visuals = {first_costume: 960021, second_costume: 960022}
        bag = fixture.GlobalGameTest.mount_skin_items_from_tables(
            self,
            selection=[20136],
            mount_profile={"colors": [22, 7, 1], "mount_id": mount_id, "charm_value": 10,
                           "color_charm_values": [4, 8, 4]},
        )
        costume_items = {
            940001: BagItem(max_stack=1, bound=True, costume=first_costume, costume_visual=visuals[first_costume]),
            940002: BagItem(max_stack=1, bound=True, costume=second_costume, costume_visual=visuals[second_costume]),
        }
        bag = replace(bag, slots=3, items=bag.items | costume_items)
        scene = Scene(11, fixture.SPAWN, mount_min_level=1)
        isolated = Scene(11, fixture.SPAWN, instance=2)
        config = {587: 0, 801: 1}
        no_mount = 2**64 - 1
        mount_request = integer(1, mount_id)
        body_part = integer(1, 2)
        factory = partial(GlobalGameServer, scene_players=True)

        def unlock_and_use(client, game, role_id, item_id):
            self.assertTrue(game.grant_item("local", role_id, item_id, 1))
            stack = dict(scalar_fields(self.take(client, 10408)[3]))
            client.send(10894, integer(1, 0) + integer(2, stack[2]) + integer(3, 1))
            self.take(client, 10408)
            self.take(client, 13062)

        def acknowledge(client, auto_mount=0):
            client.send(10276, integer(1, 1))
            self.take(client, 11606)
            wardrobe = self.take(client, 10431, repeated=True)
            self.assertEqual(self.take(client, 12336), {1: auto_mount, 2: no_mount})
            if auto_mount:
                self.take(client, 12366)
            self.take(client, 12432)
            return wardrobe

        with self.serve(scene, bag=bag,
                        starting_stats=fixture.EARLY_CONQUEST_STARTING_STATS,
                        game_factory=factory) as (web, game):
            _, owner_ticket = self.ticket(web, TEST_KEY)
            _, observer_ticket = self.ticket(web, ACCOUNTS["second"])
            with self.connect(game, owner_ticket) as owner, self.connect(game, observer_ticket) as observer:
                self.take(owner, 10003)
                self.take(observer, 10003)
                owner_id = self.create(owner, "CostumeMountOwner", profession=4)
                observer_id = self.create(observer, "CostumeMountViewer", profession=4)
                self.read_scene(owner, owner_id, class_id=scene.class_id, config=config)
                self.read_scene(observer, observer_id, class_id=scene.class_id, config=config)
                acknowledge(owner)
                acknowledge(observer)
                self.assertEqual(self.take(observer, 12507)[4], owner_id)
                self.assertEqual(self.take(owner, 12507)[4], observer_id)

                for item_id in costume_items:
                    unlock_and_use(owner, game, owner_id, item_id)
                owner.send(10631, integer(1, first_costume))
                self.assertEqual(self.take(owner, 10540), {1: 2, 2: first_costume})
                expected_costume = {1: owner_id, 8: visuals[first_costume], 42: visuals[first_costume]}
                self.assertEqual(self.take(owner, 10716), expected_costume)
                self.assertEqual(self.take(observer, 10716), expected_costume)

                self.assertTrue(game.grant_item("local", owner_id, 20136, 1))
                mount_stack = dict(scalar_fields(self.take(owner, 10408)[3]))
                owner.send(10894, integer(1, 0) + integer(2, mount_stack[2]) + integer(3, 1))
                self.take(owner, 12299)
                self.take(owner, 12336)
                self.take(owner, 13062)
                self.take(owner, 12366)
                self.take(owner, 10408)
                owner.send(12826, mount_request)
                mounted = {1: owner_id, 2: mount_id, 3: mount_fashion, 4: 100000022}
                self.assertEqual(self.take(owner, 12299), mounted)
                self.assertEqual(self.take(observer, 12299), mounted)
                self.flush_commands(owner)
                self.flush_commands(observer)

                owner.send(11614, body_part)
                self.assertEqual(self.take(owner, 13027), {1: 2, 2: 0})
                hidden_costume = {1: owner_id, 8: 31, 42: no_mount}
                self.assertEqual(self.take(owner, 10716), hidden_costume)
                self.assertEqual(self.take(observer, 10716), hidden_costume)
                owner.send(10631, integer(1, second_costume))
                self.assertEqual(self.take(owner, 10540), {1: 2, 2: second_costume})
                self.flush_commands(owner)
                self.flush_commands(observer)
                owner.send(11614, body_part)
                self.assertEqual(self.take(owner, 13027), {1: 2, 2: 1})
                expected_costume = {1: owner_id, 8: visuals[second_costume], 42: visuals[second_costume]}
                self.assertEqual(self.take(owner, 10716), expected_costume)
                self.assertEqual(self.take(observer, 10716), expected_costume)

                owner.send(11064, mount_request)
                unmounted = {1: owner_id, 2: no_mount}
                self.assertEqual(self.take(owner, 12299), unmounted)
                self.assertEqual(self.take(observer, 12299), unmounted)
                owner.send(12826, mount_request)
                self.assertEqual(self.take(owner, 12299), mounted)
                self.assertEqual(self.take(observer, 12299), mounted)

                account = web.account_for_session("second")
                with account.lock:
                    handler = game.active_handler(account, observer_id)
                    handler.enter_scene(game.role(account.id, observer_id), destination=isolated)
                self.assertEqual(self.take(observer, 10528), {1: owner_id})
                self.assertEqual(self.take(owner, 10528), {1: observer_id})
                self.read_scene(observer, observer_id, class_id=isolated.class_id, include_config=False)
                acknowledge(observer)

                with account.lock:
                    handler = game.active_handler(account, observer_id)
                    handler.enter_scene(game.role(account.id, observer_id), destination=scene)
                self.read_scene(observer, observer_id, class_id=scene.class_id, include_config=False)
                acknowledge(observer)
                snapshot = self.take(observer, 12507)
                self.assertEqual((snapshot[4], snapshot.get(7), snapshot[54], snapshot.get(58), snapshot.get(59)),
                                 (owner_id, mount_id, visuals[second_costume], mount_fashion, 100000022))
                self.assertEqual(self.take(owner, 12507)[4], observer_id)

                account = web.account_for_session("local")
                with account.lock:
                    handler = game.active_handler(account, owner_id)
                    handler.enter_scene(game.role(account.id, owner_id), destination=isolated)
                self.assertEqual(self.take(owner, 10528), {1: observer_id})
                self.assertEqual(self.take(observer, 10528), {1: owner_id})
                self.read_scene(owner, owner_id, class_id=isolated.class_id, include_config=False)
                acknowledge(owner, auto_mount=mount_id)

                with account.lock:
                    handler = game.active_handler(account, owner_id)
                    handler.enter_scene(game.role(account.id, owner_id), destination=scene)
                self.take(owner, 10954)
                owner_snapshot = self.take(owner, 12507)
                self.assertEqual((owner_snapshot[4], owner_snapshot[54]),
                                 (owner_id, visuals[second_costume]))
                wardrobe = acknowledge(owner, auto_mount=mount_id)
                selections = [value for tag, value in wardrobe if tag == 2]
                visibility = [value for tag, value in wardrobe if tag == 3]
                self.assertEqual(selections[2], second_costume)
                self.assertEqual(visibility[2], 1)

                observer_snapshot = self.take(observer, 12507)
                self.assertEqual((observer_snapshot[4], observer_snapshot[54]),
                                 (owner_id, visuals[second_costume]))
                self.assertEqual(self.take(owner, 12507)[4], observer_id)
                self.flush_commands(owner)
                self.flush_commands(observer)


if __name__ == "__main__":
    unittest.main()
