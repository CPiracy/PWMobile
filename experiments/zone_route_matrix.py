"""Synthetic adjacent-floor choices used by the local route replay."""
from itertools import pairwise, product

LAYERS = ((3551,), (3552, 3557), (3553, 3556), (3554, 3555))
REPLAY_ROUTES = ((3557, 3553, 3555), (3552, 3556, 3554), (3552, 3553, 3554), (3557, 3556, 3555))


def edges(layers):
    """Return all directed choices between adjacent layers."""
    return tuple(edge for left, right in pairwise(layers) for edge in product(left, right))


if __name__ == "__main__":
    print("From,To,Status")
    for source, destination in edges(LAYERS):
        print(f"{source},{destination},synthetic")
