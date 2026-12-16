"""Name suggestions for the local character creator."""

from random import sample

from pwm.protocol.global_wire import blob, integer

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
IN_LIST = ",".join("?" for _ in NAME_KEYS)


def random_names_packet(database):
    """Encode both name lists for an authenticated character creator.

    Filter available combinations using the same case-insensitive keys as
    character creation. A suggestion stays free until a role uses that name.

    Args:
        database: Open world connection containing existing character names.

    Returns:
        Candidate strings for both lists and the name-generation enabled flag.
    """
    used = database.execute(f"SELECT name_key FROM characters WHERE name_key IN ({IN_LIST})", NAME_KEYS)
    taken = {row[0] for row in used}
    available = [name for name, key in zip(NAME_CANDIDATES, NAME_KEYS) if key not in taken]
    names = sample(available, min(len(available), 2 * SUGGESTIONS_PER_LIST))
    return b"".join(blob(1 + index % 2, name.encode()) for index, name in enumerate(names)) + integer(3, 1)
