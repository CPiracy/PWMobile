"""Name suggestions for the local character creator."""

from random import sample

from pwm.db.accounts import taken_names
from pwm.protocol.catalog import command_type

REQUEST_NAMES = 12293
NAME_SUGGESTIONS = 11972
SUGGESTIONS_PER_LIST = 8
NAME_PREFIXES = (
    "Alder",
    "Bay",
    "Birch",
    "Briar",
    "Cedar",
    "Clover",
    "Fern",
    "Hazel",
    "Juniper",
    "Larch",
    "Linden",
    "Maple",
    "Rowan",
    "Sage",
    "Willow",
    "Yarrow",
)
NAME_SUFFIXES = (
    "Brook",
    "Cloud",
    "Cove",
    "Dawn",
    "Dune",
    "Fall",
    "Field",
    "Glen",
    "Grove",
    "Hill",
    "Lake",
    "Meadow",
    "Mist",
    "Reed",
    "Vale",
    "Wind",
)
NAME_CANDIDATES = tuple(prefix + suffix for prefix in NAME_PREFIXES for suffix in NAME_SUFFIXES)
NAME_KEYS = tuple(name.casefold() for name in NAME_CANDIDATES)


def random_names_packet(database):
    """Encode both name lists for an authenticated character creator.

    Filter available combinations using the same case-insensitive keys as
    character creation. A suggestion stays free until a role uses that name.

    Args:
        database: Open world connection containing existing character names.

    Returns:
        Candidate strings for both lists and the name-generation enabled flag.
    """
    taken = taken_names(database, NAME_KEYS)
    available = [name for name, key in zip(NAME_CANDIDATES, NAME_KEYS) if key not in taken]
    names = sample(available, min(len(available), 2 * SUGGESTIONS_PER_LIST))
    return command_type(NAME_SUGGESTIONS)(f1=names[::2], f2=names[1::2], f3=True).SerializeToString()
