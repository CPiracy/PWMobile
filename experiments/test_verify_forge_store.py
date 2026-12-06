from verify_forge_store import verify_purchase
import unittest


class ForgeStoreVerificationTest(unittest.TestCase):
    def test_exact_purchase_and_bag_delta_are_required(self):
        before = (100, {0: (6100, 51, 1, 2)})
        weapon = {**before[1], 1: (96568, 52, 1, 1)}
        trade = {"event": "game_shop_trade", "role_id": 7, "operation": "buy", "shop_id": 8, "slots": [1]}
        verify_purchase(before, (50, weapon), [trade])
        for after, events in (((51, weapon), [trade]), ((50, before[1]), [trade]),
                              ((50, weapon), [trade, trade]), ((50, weapon), [dict(trade, shop_id=1)]),
                              ((50, weapon), [dict(trade, slots=[0])])):
            with self.subTest(after=after, events=events), self.assertRaises(ValueError):
                verify_purchase(before, after, events)
