"""Checks for the synthetic zone route survey."""

import unittest

from zone_route_matrix import LAYERS, edges


class RouteMatrixTest(unittest.TestCase):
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
