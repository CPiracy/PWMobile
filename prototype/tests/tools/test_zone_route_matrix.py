"""Checks for the synthetic zone route survey."""

import unittest

from zone_route_matrix import LAYERS, edges


class RouteMatrixTest(unittest.TestCase):
    def test_abyssal_examples_require_an_independent_event_for_every_requested_room(self):
        """Keep the chosen destination tied to one eligible row, independent of input order."""
        from zone_route_matrix import abyssal_examples

        rows = [
            {"Id": "601", "SceneClassId": "3503", "EvtType": "7", "PreEvtId": "-1"},
            {"Id": "605", "SceneClassId": "3503", "EvtType": "7", "PreEvtId": "-1"},
            {"Id": "5", "SceneClassId": "3503", "EvtType": "7", "PreEvtId": "3"},
            {"Id": "1", "SceneClassId": "3506", "EvtType": "1", "PreEvtId": "-1"},
            {"Id": "604", "SceneClassId": "3506", "EvtType": "7", "PreEvtId": "-1"},
        ]
        for order in (rows, reversed(rows)):
            self.assertEqual(abyssal_examples(order, (3503, 3506)), {3503: 601, 3506: 604})
        with self.assertRaisesRegex(ValueError, "3506"):
            abyssal_examples(rows[:-1], (3503, 3506))
        with self.assertRaisesRegex(ValueError, "601"):
            abyssal_examples([*rows, rows[0] | {"SceneClassId": "3506"}], (3503, 3506))

    def test_all_adjacent_layer_choices_are_listed(self):
        expected = {
            (3551, 3552),
            (3551, 3557),
            (3552, 3553),
            (3552, 3556),
            (3557, 3553),
            (3557, 3556),
            (3553, 3554),
            (3553, 3555),
            (3556, 3554),
            (3556, 3555),
        }
        self.assertEqual(set(edges(LAYERS)), expected)
        self.assertEqual(len(edges(LAYERS)), len(expected))

    def test_empty_layers_have_no_edges(self):
        self.assertEqual(edges(()), ())
        self.assertEqual(edges(((1,),)), ())
        self.assertEqual(edges(((1,), (), (2,))), ())

    def test_replays_cover_every_synthetic_edge(self):
        from zone_route_matrix import REPLAY_ROUTES

        observed = {(a, b) for route in REPLAY_ROUTES for a, b in zip((3551, *route), route)}
        self.assertEqual(observed, set(edges(LAYERS)))
        for route in REPLAY_ROUTES:
            self.assertEqual(len(route), len(LAYERS) - 1)
            for scene, layer in zip(route, LAYERS[1:]):
                self.assertIn(scene, layer)
