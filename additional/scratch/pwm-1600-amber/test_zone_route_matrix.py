"""Checks for the synthetic zone route survey."""
import unittest

from zone_route_matrix import edges, LAYERS


class RouteMatrixTest(unittest.TestCase):
    def test_all_adjacent_layer_choices_are_listed(self):
        expected = {(3551, 3552), (3551, 3557),
                    (3552, 3553), (3552, 3556),
                    (3557, 3553), (3557, 3556),
                    (3553, 3554), (3553, 3555),
                    (3556, 3554), (3556, 3555)}
        self.assertEqual(set(edges(LAYERS)), expected)
        self.assertEqual(len(edges(LAYERS)), len(expected))

    def test_empty_layers_have_no_edges(self):
        self.assertEqual(edges(()), ())
        self.assertEqual(edges(((1,),)), ())
        self.assertEqual(edges(((1,), (), (2,))), ())
