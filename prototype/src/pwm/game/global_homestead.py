"""Homestead Tribe maps and private homes for the authored TCP profile."""

from dataclasses import dataclass
from math import floor, isfinite
from struct import unpack

from pwm.game.global_inventory import positive_item_integer
from pwm.game.local_campaign import CONTENT, load
from pwm.game.local_rules import RuleError
from pwm.protocol.global_wire import blob, integer, real, scalar_fields

REGION_HOME_COUNTS_REQUEST = 11795
REGION_HOME_COUNTS = 12766
REGION_CHANNELS_REQUEST = 11162
REGION_CHANNELS = 11847
CHANNEL_MAP_REQUEST = 10051
CHANNEL_MAP = 11251
SETTLE_HOME = 10677
FREE_SETTLEMENT = 12640
SYNC_HOME_DATA = 12510
ENTER_HOME = 11866
OPEN_DECORATION = 12289
DECORATION_OPENED = 12738
DECORATION_TYPE_LIMIT_FIELD = 1698
DECORATION_COUNT_LIMIT_FIELD = 1765
WORKSHOP_BUILD = 12422
WORKSHOP_OPEN_FIELD = 849
REDWOOD_STOOL = 14
REDWOOD_COSTS = (33, 16, 16)
MAX_WORKSHOP_QUANTITY = 999
FURNITURE_POSITION_TOLERANCE = 0.01
OPERATE_SCENE_BUILDING = 12712
SCENE_BUILDING_UPDATE = 10971
UPGRADE_HOME_FUNCTION = 10984
HOME_FUNCTION_UPGRADED = 12966
SELF_HOME_TYPE = 1
SCENE_HOME_TYPE = 2
MOVE_BUILDING = 2
PLACED_BUILDING = 2
OPEN_HOME_FIELD = 824
OPEN_HOME_LEVEL_FIELD = 825
OPEN_HOME_LEVEL = 79
REGION_COUNT = 12
PLOTS_PER_REGION = 20
NO_HOME_GUID = 2**64 - 1
MAP_REQUESTS = (REGION_HOME_COUNTS_REQUEST, REGION_CHANNELS_REQUEST, CHANNEL_MAP_REQUEST)
MAX_HOME_STAT = 2**31 - 1
PERSONAL_HOME_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_personal_homes (
        home_guid INTEGER PRIMARY KEY AUTOINCREMENT,
        character_id INTEGER NOT NULL UNIQUE REFERENCES global_roles (character_id) ON DELETE CASCADE
    )
"""
HOME_SETTLEMENT_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_home_settlements (
        home_guid INTEGER PRIMARY KEY REFERENCES global_personal_homes (home_guid) ON DELETE CASCADE,
        region INTEGER NOT NULL CHECK (region >= 0),
        plot INTEGER NOT NULL CHECK (plot >= 0),
        UNIQUE (region, plot)
    )
"""


@dataclass(frozen=True)
class HomeStats:
    """Provide optional client snapshot values for the authored home UI."""

    level: int
    plant: int
    tame: int
    mining: int

    def __post_init__(self):
        """Validate the authored values for the client home snapshot.

        Raises:
            ValueError: A value is not a nonnegative signed int32.
        """
        if not all(
            type(value) is int and 0 <= value <= MAX_HOME_STAT
            for value in (self.level, self.plant, self.tame, self.mining)
        ):
            raise ValueError("Home snapshot stats must be nonnegative int32 values")

    @classmethod
    def parse(cls, config):
        """Parse the exact optional Home UI snapshot fields.

        Args:
            config: Mapping with level, plant, tame, and mining values.

        Returns:
            Validated client snapshot values.

        Raises:
            ValueError: Fields are missing, extra, or outside the supported range.
        """
        if not isinstance(config, dict) or config.keys() != {"level", "plant", "tame", "mining"}:
            raise ValueError("Home stats require level, plant, tame, and mining")
        return cls(**config)

    def message(self):
        """Encode the confirmed Global 12510 fields for the authored UI fixture.

        Returns:
            Protobuf fields 8 through 11 for the home scene snapshot.
        """
        return integer(8, self.level) + integer(9, self.plant) + integer(10, self.tame) + integer(11, self.mining)


@dataclass(frozen=True)
class HomeFunctionUpgrade:
    """Describe one optional authored transition between two function entries."""

    old_guid: int
    old_config_id: int
    new_guid: int
    new_config_id: int
    material_id: int
    quantity: int

    def __post_init__(self):
        """Check identifiers and cost for a single transition.

        Raises:
            ValueError: Entry identifiers are invalid or repeated, or the material cost is invalid.
        """
        if (
            not all(type(guid) is int and 0 < guid < NO_HOME_GUID for guid in (self.old_guid, self.new_guid))
            or self.old_guid == self.new_guid
            or self.old_config_id == self.new_config_id
            or not all(
                positive_item_integer(value)
                for value in (self.old_config_id, self.new_config_id, self.material_id, self.quantity)
            )
        ):
            raise ValueError("A home function upgrade requires distinct entries and positive IDs and quantity")

    @classmethod
    def parse(cls, config):
        """Validate one upgrade in the authored home scene profile.

        Args:
            config: Mapping with the old and new function GUIDs, their
                configuration IDs, the material ID, and its quantity.

        Returns:
            The validated function transition.

        Raises:
            ValueError: Required fields are missing or outside their supported range.
        """
        if not isinstance(config, dict) or config.keys() != {
            "old_guid",
            "old_config_id",
            "new_guid",
            "new_config_id",
            "material_id",
            "quantity",
        }:
            raise ValueError("A home function upgrade requires two function entries and a material cost")
        return cls(**config)


def requested_home_function(payload):
    """Read the home and selected function GUIDs from an upgrade request.

    Args:
        payload: Protobuf body of the function upgrade request.

    Returns:
        The home and function GUIDs, or None for a malformed request.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    if len(fields) == len(values) == 2:
        return values[1], values[2]
    return None


def personal_home(database, role_id):
    """Find the permanent home GUID for the selected role.

    Args:
        database: Open local world connection.
        role_id: Character GUID.

    Returns:
        Assigned home GUID or None before assignment.
    """
    row = database.execute("SELECT home_guid FROM global_personal_homes WHERE character_id = ?", (role_id,)).fetchone()
    return row[0] if row is not None else None


def personal_home_owner(database, home_guid):
    """Find the owner of the requested authored home.

    Args:
        database: Open local world connection.
        home_guid: Unsigned client identifier for the home.

    Returns:
        Character ID of the owner or None for an unassigned home GUID.
    """
    if home_guid > 2**63 - 1:
        return None
    row = database.execute(
        "SELECT character_id FROM global_personal_homes WHERE home_guid = ?", (home_guid,)
    ).fetchone()
    return row[0] if row is not None else None


def can_visit_home(database, owner_id, role_id, now):
    """Check admission using the owner's authored plot permission.

    Args:
        database: Open local world connection.
        owner_id: Character ID of the assigned home owner.
        role_id: Character requesting entry.
        now: Current time in Unix seconds for restoring the owner's campaign.

    Returns:
        Whether the role owns the home or has an active plot grant.
    """
    if role_id == owner_id:
        return True
    try:
        load(database, owner_id, now).plot_view(owner_id, role_id)
    except RuleError:
        return False
    return True


def prepare_personal_home(database, role_id, *, eligible):
    """Give an eligible role one persistent home assignment.

    An existing assignment is returned even if the role's current level
    falls below the threshold for new assignments.

    Args:
        database: Open autocommit connection to the local world.
        role_id: Selected character eligible to receive a home.
        eligible: Whether this role meets the authored assignment rule.

    Returns:
        Home GUID or None if the role has yet to qualify.
    """
    guid = personal_home(database, role_id)
    if guid is None and eligible:
        database.execute(
            """
            INSERT INTO global_personal_homes (character_id) VALUES (?) ON CONFLICT (character_id) DO NOTHING
        """,
            (role_id,),
        )
        guid = personal_home(database, role_id)
    return guid


def personal_home_message(home_guid, role_id):
    """Encode the selected role's self-home binding.

    Args:
        home_guid: Stable identifier assigned to the personal home.
        role_id: Character GUID of the master.

    Returns:
        Encoded self-home synchronization payload.
    """
    return integer(1, SELF_HOME_TYPE) + integer(2, home_guid) + integer(3, role_id)


def requested_home(payload):
    """Read the home GUID from a single-field entry request.

    Args:
        payload: Protobuf body of the entry request.

    Returns:
        Requested GUID or None if the request is malformed.
    """
    try:
        ((_, guid),) = scalar_fields(payload, wire_types={1: 0})
    except (IndexError, ValueError):
        return None
    return guid if 0 < guid < NO_HOME_GUID else None


def home_layout_message(
    home_guid, owner_id, campaign, grid_origin, function_upgrade=None, home_stats=None, master_name=None
):
    """Encode the current placement and configured function for the home scene.

    Args:
        home_guid: Stable identifier of the home whose scene was assigned.
        owner_id: Character who owns that home.
        campaign: Authorized owner's loaded plot state.
        grid_origin: Home grid origin used to encode furniture positions.
        function_upgrade: Optional authored function and its available upgrade.
        home_stats: Optional client snapshot values for the native upgrade UI.
        master_name: Optional canonical name of the character who owns this home.

    Returns:
        Native SceneHome payload carrying the replacement element list and,
        when configured, the current function list.
    """
    base_x, base_y, base_z = map(floor, grid_origin)
    payload = integer(1, SCENE_HOME_TYPE) + integer(2, home_guid) + integer(3, owner_id)
    if master_name is not None:
        payload += blob(4, master_name.encode("utf-8"))
    catalog = CONTENT["plot"]["objects"]
    for item in campaign.plot_objects():
        wire_id = item.get("furniture_id") or catalog.get(item["kind"], {}).get("wire_id")
        if wire_id is not None:
            x, z = item["cell"]
            element = (
                integer(1, item["guid"])
                + integer(2, wire_id)
                + integer(3, 0)
                + real(4, base_x + x)
                + real(5, base_y)
                + real(6, base_z + z)
            )
            payload += blob(20, element)
    payload += integer(48, 1)
    if function_upgrade is not None:
        if function_upgrade.old_guid in campaign.data.get("home_function_upgrades", ()):
            guid, config_id = function_upgrade.new_guid, function_upgrade.new_config_id
        else:
            guid, config_id = function_upgrade.old_guid, function_upgrade.old_config_id
        payload += blob(64, integer(1, guid) + integer(2, config_id)) + integer(66, 1)
    if home_stats is not None:
        payload += home_stats.message()
    return payload


def workshop_home_stats(campaign, starting):
    """Report the three home resource balances after the saved Workshop crafts.

    The authored profile supplies starting resources. One durable count records
    the granted stools and the resource costs together.

    Args:
        campaign: Authorized owner's loaded plot state.
        starting: Configured initial HomeData values.

    Returns:
        HomeData values with the remaining plant, tame, and mining resources.
    """
    stools = campaign.data.get("home_workshop_stools", 0)
    balances = (starting.plant, starting.tame, starting.mining)
    remaining = (max(0, balance - stools * cost) for balance, cost in zip(balances, REDWOOD_COSTS, strict=True))
    return HomeStats(starting.level, *remaining)


def apply_home_workshop(payload, home_guid, campaign, starting):
    """Spend HomeData resources and add the requested Redwood Stools to total ownership.

    The matched recipe has no backpack item cost. This profile uses the three
    displayed base costs and serves the committed result as a full home snapshot.

    Args:
        payload: Native build request for the authorized home.
        home_guid: Stable ID of the caller's own home.
        campaign: Owner's plot state in a write transaction.
        starting: Configured initial HomeData values.

    Returns:
        Whether the request could be fulfilled and changed the plot state.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0}))
    except (IndexError, ValueError):
        return False

    request = dict(fields)
    if (
        len(fields) != 3
        or len(request) != 3
        or request[1] != home_guid
        or request[2] != REDWOOD_STOOL
        or not 1 <= request[3] <= MAX_WORKSHOP_QUANTITY
        or starting.level < 1
    ):
        return False

    quantity = request[3]
    remaining = workshop_home_stats(campaign, starting)
    balances = (remaining.plant, remaining.tame, remaining.mining)
    if any(balance < quantity * cost for balance, cost in zip(balances, REDWOOD_COSTS, strict=True)):
        return False
    campaign.data["home_workshop_stools"] = campaign.data.get("home_workshop_stools", 0) + quantity
    return True


def home_furniture_counts(campaign, starter_id, workshop):
    """Combine the configured starter with furniture earned in the enabled Workshop.

    Args:
        campaign: Authorized owner's loaded plot state.
        starter_id: Optional ID of the single author-configured decoration.
        workshop: Whether the crafted furniture is available in this profile.

    Returns:
        Total owned quantities keyed by furniture ID.
    """
    owned = {starter_id: 1} if starter_id is not None else {}
    if workshop and (stools := campaign.data.get("home_workshop_stools", 0)):
        owned[REDWOOD_STOOL] = owned.get(REDWOOD_STOOL, 0) + stools
    return owned


def home_furniture_ownership(owned):
    """Encode the owner's total quantity independently of placement.

    The client subtracts placed objects from this quantity. Removing the total
    or sending zero after saving a placement makes the card undercount.

    Args:
        owned: Total owned quantities keyed by furniture ID.

    Returns:
        Replacement snapshot fields for this home owner's stock.
    """
    if not owned:
        return b""
    return b"".join(blob(65, integer(1, item) + integer(2, count)) for item, count in owned.items()) + integer(67, 1)


def requested_decoration_home(payload, owner_id):
    """Read the activation or exit requested by the current home owner.

    Args:
        payload: Native editor mode request body.
        owner_id: Selected role proven to own the current scene.

    Returns:
        Home GUID and begin flag, or None for an unsupported action or master.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    if len(fields) == len(values) == 3 and values[2] in (0, 1) and values[3] == owner_id:
        return values[1], bool(values[2])
    return None


def requested_home_building(payload, home_guid, owner_id):
    """Decode one placed, unrotated object in its authorized home.

    Args:
        payload: Native editor save request body.
        home_guid: Home of the selected master and current scene instance.
        owner_id: Selected role proven to own the current scene.

    Returns:
        Fields, floating-point coordinates and encoded element, or None.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0, 4: 2}))
        request = dict(fields)
        if (
            len(fields) != 4
            or request.get(1) != home_guid
            or request.get(2) != owner_id
            or request.get(3) != MOVE_BUILDING
            or 4 not in request
        ):
            return None
        fields = list(scalar_fields(request[4], wire_types={1: 0, 2: 0, 3: 0, 4: 0, 5: 5, 6: 5, 7: 5}))
        item = dict(fields)
        if len(fields) != 7 or len(item) != 7 or item[3] != PLACED_BUILDING or item[4] != 0:
            return None
        position = tuple(unpack("<f", item[field])[0] for field in (5, 6, 7))
    except (IndexError, ValueError):
        return None
    return item, position, request[4]


def _snap_furniture_position(position):
    """Return the nearest furniture grid point within the editor tolerance.

    Native placement and movement both send positions sampled from the scene.
    Use the same tolerance so both actions resolve to the same saved cell.

    Args:
        position: Floating-point coordinates from the native editor.

    Returns:
        The rounded coordinates, or None for a nonfinite or off-grid point.
    """
    if not all(isfinite(value) for value in position):
        return None
    snapped = tuple(map(round, position))
    if any(abs(value - cell) > FURNITURE_POSITION_TOLERANCE for value, cell in zip(position, snapped, strict=True)):
        return None
    return snapped


def place_home_furniture(payload, home_guid, owner_id, campaign, grid_origin, owned):
    """Place one available decoration on the authored home grid.

    Args:
        payload: Native editor save body with the preview's zero GUID.
        home_guid: Home of the selected master and current scene instance.
        owner_id: Selected role proven to own the current scene.
        campaign: Owner's plot state in a write transaction.
        grid_origin: Home grid origin used to resolve the requested grid cell.
        owned: Total quantities available to this home profile before placement.

    Returns:
        Whether the decoration was placed.

    Raises:
        RuleError: The destination is outside the authorized plot or occupied.
    """
    decoded = requested_home_building(payload, home_guid, owner_id)
    if decoded is None:
        return False
    item, position, _ = decoded
    furniture_id = item[2]
    if item[1] != 0 or furniture_id not in owned:
        return False
    snapped = _snap_furniture_position(position)
    if snapped is None:
        return False
    base_x, base_y, base_z = map(floor, grid_origin)
    x, y, z = snapped
    if y != base_y:
        return False
    return campaign.place_plot_furniture(furniture_id, [x - base_x, z - base_z], owned[furniture_id])


def move_home_building(payload, home_guid, owner_id, campaign, grid_origin):
    """Apply a single placed object's position change to the authored grid.

    Args:
        payload: Native editor save request body.
        home_guid: Home of the selected master and current scene instance.
        owner_id: Selected role proven to own the current scene.
        campaign: Owner's plot state in a write transaction.
        grid_origin: Home grid origin used to resolve the requested grid cell.

    Returns:
        Native update payload if the object moved, or None for an unsupported or repeated edit.

    Raises:
        RuleError: The destination is outside the authorized plot or occupied.
    """
    decoded = requested_home_building(payload, home_guid, owner_id)
    if decoded is None:
        return None
    item, (x, y, z), element = decoded
    base_x, base_y, base_z = map(floor, grid_origin)
    current = next((entry for entry in campaign.plot_objects() if entry["guid"] == item[1]), None)
    if current is None:
        return None
    furniture_id = current.get("furniture_id")
    current_wire_id = furniture_id or CONTENT["plot"]["objects"].get(current["kind"], {}).get("wire_id")
    if current_wire_id != item[2]:
        return None
    if furniture_id is None:
        if y != base_y or not x.is_integer() or not z.is_integer():
            return None
        snapped = (int(x), base_y, int(z))
    else:
        snapped = _snap_furniture_position((x, y, z))
        if snapped is None or snapped[1] != base_y:
            return None
    destination = [snapped[0] - base_x, snapped[2] - base_z]
    if destination == current["cell"]:
        return None
    campaign.plot_move((current["cell"], destination))
    return integer(2, home_guid) + integer(3, MOVE_BUILDING) + blob(4, element)


def free_home_settlement(database, home_guid):
    """Check whether an assigned personal home still has its free plot claim.

    Args:
        database: Open world connection.
        home_guid: The current role's assigned home identifier.

    Returns:
        True when the assigned home has no settled plot.
    """
    occupied = database.execute("SELECT 1 FROM global_home_settlements WHERE home_guid = ?", (home_guid,)).fetchone()
    return occupied is None


def settle_home(database, role_id, payload):
    """Assign a free plot to the current role's already issued home.

    The world exposes one channel per region. Its uniqueness constraints
    protect both a plot and a home's first free settlement in one write.

    Args:
        database: SQLite connection in the caller's write transaction.
        role_id: Selected character requesting the plot.
        payload: Encoded region, channel, plot and client cost.

    Returns:
        True when the home successfully settles at a previously free plot.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0, 4: 0}))
    except (IndexError, ValueError):
        return False
    values = dict(fields)
    if len(fields) != 4 or values.keys() != {1, 2, 3, 4}:
        return False
    region, channel, plot, cost = (values[tag] for tag in range(1, 5))
    if not (region in range(REGION_COUNT) and channel == 0 and plot in range(PLOTS_PER_REGION) and cost == 0):
        return False
    inserted = database.execute(
        """
        INSERT INTO global_home_settlements (home_guid, region, plot)
        SELECT home_guid, ?, ? FROM global_personal_homes WHERE character_id = ?
        ON CONFLICT DO NOTHING
    """,
        (region, plot, role_id),
    )
    return inserted.rowcount == 1


def map_reply(message, payload, database=None):
    """Read one region, channel, or occupancy snapshot from the authored map.

    Args:
        message: Opcode identifying the requested part of the map.
        payload: Encoded region and channel when the request uses them.
        database: SQLite connection with personal homes, or None for an empty map.

    Returns:
        Response opcode and body, or None for an invalid request.
    """
    if message == REGION_HOME_COUNTS_REQUEST:
        if payload:
            return None
        counts = {}
        if database is not None:
            counts = dict(database.execute("SELECT region, COUNT(*) FROM global_home_settlements GROUP BY region"))
        return REGION_HOME_COUNTS, b"".join(integer(1, counts.get(region, 0)) for region in range(REGION_COUNT))
    try:
        fields = tuple(scalar_fields(payload, wire_types={1: 0, 2: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    region = values.get(1)
    if region not in range(REGION_COUNT):
        return None
    if message == REGION_CHANNELS_REQUEST and len(fields) == 1:
        return REGION_CHANNELS, (
            integer(1, region) + integer(2, 0) + blob(3, b"") + integer(4, 0) + integer(5, 0) + blob(6, b"")
        )
    if message == CHANNEL_MAP_REQUEST and len(fields) == 2 and values.get(2) == 0:
        snapshot = integer(1, region) + integer(2, 0) + integer(6, NO_HOME_GUID)
        if database is not None:
            for plot, home_guid, profession, sex in database.execute(
                """
                SELECT s.plot, s.home_guid, r.profession, r.sex
                FROM global_home_settlements AS s
                JOIN global_personal_homes AS h USING (home_guid)
                JOIN global_roles AS r USING (character_id)
                WHERE s.region = ? ORDER BY s.plot
            """,
                (region,),
            ):
                snapshot += (
                    integer(3, plot)
                    + integer(4, home_guid)
                    + integer(5, 1)
                    + integer(7, 0)
                    + integer(8, profession)
                    + integer(9, sex)
                    + blob(10, b"")
                )
        return CHANNEL_MAP, snapshot
    return None
