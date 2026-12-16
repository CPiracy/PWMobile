import unittest

from protocol.examples import example_body

from pwm.game.global_market import Lot, Market, MarketProfile
from pwm.protocol.global_market_wire import (
    BUY_MARKET_ITEM,
    CLOSE_MARKET,
    GET_MARKET,
    OPEN_MARKET,
    RESERVE_MARKET_ITEM,
    RETURN_MARKET_ITEM,
    closed_market_message,
    market_arguments,
    market_lot_message,
    own_market_message,
    public_market_message,
)
from pwm.protocol.global_wire import blob, integer, scalar_fields


class MarketWireTest(unittest.TestCase):
    def test_visitor_and_owner_receive_distinct_open_and_closed_snapshots(self):
        lab = MarketProfile({}, 2, 10, 10, {})
        stall = Market(7, 21, "Supply", 40, 60)
        lots = [Lot(1, 7, 912, 2301, 2, 100, 2, 20, 1770000000)]
        pos = (1.5, 0.0, -2.0)
        self.assertEqual(public_market_message(stall, "Seller", lab, 11, pos, lots), example_body(10486, "visit"))
        self.assertEqual(closed_market_message(21), example_body(10486, "closed"))
        self.assertEqual(
            own_market_message(stall, 40, 60, lab, 11, pos, lots, available=True), example_body(12599, "open")
        )
        self.assertEqual(
            own_market_message(None, 40, 60, lab, 11, pos, [], available=False), example_body(12599, "closed")
        )

    def test_requests_keep_market_lot_and_source_guids_distinct(self):
        cases = (
            (OPEN_MARKET, blob(1, b"Field Supplies"), ("Field Supplies",)),
            (CLOSE_MARKET, b"", ()),
            (GET_MARKET, integer(1, 21), (21,)),
            (RESERVE_MARKET_ITEM, integer(1, 912) + integer(2, 300) + integer(3, 5), (912, 300, 5)),
            (RETURN_MARKET_ITEM, integer(1, 846), (846,)),
            (BUY_MARKET_ITEM, integer(1, 15) + integer(2, 846) + integer(3, 2), (15, 846, 2)),
        )
        for opcode, payload, expected in cases:
            with self.subTest(opcode=opcode):
                self.assertEqual(market_arguments(opcode, payload), expected)

    def test_rejects_malformed_or_ambiguous_requests(self):
        cases = (
            (OPEN_MARKET, blob(1, b"\xff")),
            (OPEN_MARKET, blob(1, ("A" * 15).encode())),
            (CLOSE_MARKET, integer(1, 1)),
            (RESERVE_MARKET_ITEM, integer(1, 7) + integer(2, 100) + integer(3, 0)),
            (BUY_MARKET_ITEM, integer(1, 15) + integer(2, 846) + integer(3, 2) + integer(3, 5)),
            (BUY_MARKET_ITEM, integer(1, 2**31) + integer(2, 846) + integer(3, 2)),
            (RETURN_MARKET_ITEM, b"\x08"),
        )
        for opcode, payload in cases:
            with self.subTest(opcode=opcode, payload=payload):
                self.assertIsNone(market_arguments(opcode, payload))

    def test_listing_uses_the_lot_guid_in_the_item_message(self):
        offer = dict(scalar_fields(market_lot_message(2301, 846, 5, 300, 1770000000)))
        self.assertEqual(offer[1], 300)
        self.assertEqual(dict(scalar_fields(offer[2])), {1: 2301, 2: 846, 3: 0, 4: 5, 5: 1770000000})
