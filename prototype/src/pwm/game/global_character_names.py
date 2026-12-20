"""Name suggestions for the local character creator."""

import csv
from random import sample
from unicodedata import normalize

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


def read_name_table(path):
    """Load localized prefix and suffix groups once for the world.

    Args:
        path: Mounted RandomNames_JD table.

    Returns:
        Male and female candidate lists in the order used by the local server.

    Raises:
        ValueError: A row is invalid or a required group is absent.
    """
    groups = {number: [] for number in ("1", "2", "3", "4")}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        if not reader.fieldnames or not {"Id", "GroupID", "Name"} <= set(reader.fieldnames):
            raise ValueError(f"Missing random name columns in {path}")
        for row in reader:
            key = row["Id"]
            if key == "INT" or (key and key.startswith("#")):
                continue
            group, part = row["GroupID"], row["Name"]
            if (
                not key
                or not key.isdecimal()
                or group not in groups
                or not part
                or not part.strip()
                or not part.isprintable()
            ):
                raise ValueError(f"Invalid random name at {path}:{reader.line_num}")
            groups[group].append(part.strip())
    if not all(groups.values()):
        raise ValueError("Random names require all four groups")
    return ((groups["3"], groups["4"]), (groups["1"], groups["2"]))


def suggest_names(database, parts, used):
    """Find free names without sending a whole Cartesian product to storage.

    Args:
        database: Current world transaction.
        parts: Prefix and suffix lists for this group.
        used: Normalized suggestions already selected for this response.

    Returns:
        At most eight free names in randomized order.
    """
    prefixes, suffixes = parts
    prefixes = sample(prefixes, len(prefixes))
    suffixes = sample(suffixes, len(suffixes))
    candidates = (
        (prefix, suffixes[(index + offset) % len(suffixes)])
        for offset in range(len(suffixes))
        for index, prefix in enumerate(prefixes)
    )
    names = []
    while len(names) < SUGGESTIONS_PER_LIST:
        batch = {}
        for prefix, suffix in candidates:
            name = normalize("NFC", prefix + suffix)
            key = normalize("NFC", name.casefold())
            if key not in used and 1 <= len(name) <= 32:
                batch.setdefault(key, name)
            if len(batch) == 64:
                break
        if not batch:
            break
        taken = taken_names(database, tuple(batch))
        for key in sample(list(batch), len(batch)):
            if key not in taken:
                names.append(batch[key])
                used.add(key)
                if len(names) == SUGGESTIONS_PER_LIST:
                    break
    return names


def random_names_packet(database, groups=None):
    """Encode both name lists for an authenticated character creator.

    Filter available combinations using the same case-insensitive keys as
    character creation. A suggestion stays free until a role uses that name.

    Args:
        database: Open world connection containing existing character names.
        groups: Optional localized name groups from the mounted resources.

    Returns:
        Candidate strings for both lists and the name-generation enabled flag.
    """
    if groups is not None:
        used = set()
        male, female = (suggest_names(database, parts, used) for parts in groups)
        return command_type(NAME_SUGGESTIONS)(f1=male, f2=female, f3=bool(male or female)).SerializeToString()
    taken = taken_names(database, NAME_KEYS)
    available = [name for name, key in zip(NAME_CANDIDATES, NAME_KEYS) if key not in taken]
    names = sample(available, min(len(available), 2 * SUGGESTIONS_PER_LIST))
    return command_type(NAME_SUGGESTIONS)(f1=names[::2], f2=names[1::2], f3=True).SerializeToString()
