"""Adapt one authored Chief/Member guild to the native JOIN authority packets."""

from contextlib import closing
from dataclasses import dataclass
import sqlite3

from pwm.game.global_game import GAME_CONFIG, GUILD_INFO, OPEN_GUILD, GameHandler, GlobalGameServer, ScenePlayer, record
from pwm.protocol.global_wire import blob, integer, scalar_fields, transform
from pwm.game import local_guild
from pwm.game.local_rules import RuleError


REQUEST_GUILD_INFO = 11369
REQUEST_MEMBER_LIST = 12274
MEMBER_LIST = 12572
CHANGE_AUTHORITY = 12551
UPDATE_AUTHORITY = 12526
CHIEF_JOB = 0
MEMBER_JOB = 4
JOIN = 1
JOB_NAMES = (b"Chief", b"Vice Chief", b"Tangzhu", b"Elite", b"Member", b"Reserve")


@dataclass(frozen=True)
class GuildAuthorityFrame:
    """Keep a private fixture reply in the scene FIFO until delivery is authorized."""

    wire_id: int
    player: ScenePlayer
    guild_id: int


def authored_pair(database, role_id):
    """Read an accepted Chief and Member from the acting role's actual guild.

    The fixture requires a single ordinary member because the existing author
    invitation right is stored per character, while Global edits a whole job.

    Args:
        database: Connection in the caller's read or write transaction.
        role_id: Current role requesting the guild view or trying to edit it.

    Returns:
        The guild and exactly two accepted native members, or None.
    """
    guild = local_guild.membership(database, role_id)
    if guild is None:
        return None
    roles = database.execute("""
        SELECT c.id, c.name, g.sex, g.profession, COALESCE(s.level, 1) AS level, m.can_invite
        FROM local_guild_relationships AS m
        JOIN characters AS c ON c.id = m.character_id
        JOIN global_roles AS g ON g.character_id = c.id
        LEFT JOIN global_role_stats AS s ON s.character_id = c.id
        WHERE m.guild_id = :guild AND m.accepted = 1
        ORDER BY c.id <> :chief, c.id
    """, {"guild": guild["id"], "chief": guild["leader_id"]}).fetchall()
    accepted, = database.execute("""
        SELECT COUNT(*) FROM local_guild_relationships WHERE guild_id = ? AND accepted = 1
    """, (guild["id"],)).fetchone()
    if accepted != 2 or len(roles) != accepted or roles[0]["id"] != guild["leader_id"]:
        return None
    return guild, roles


def encode_authority(member_mask, tag):
    """Encode the authored JOIN-only permission for all six wire job slots.

    Args:
        member_mask: Effective Member JOIN capability, zero or one.
        tag: Repeated authority field for the selected response.

    Returns:
        The ordered protobuf field sequence.
    """
    return b"".join(integer(tag, mask) for mask in (JOIN, 0, 0, 0, member_mask, 0))


def encode_roster(roles, tag):
    """Encode actual role identity and the two authored job assignments.

    Global reads the nested visibility record for every member. This profile
    leaves online status visible and supplies no date for hiding it.

    Args:
        roles: Chief and accepted Member, in that order.
        tag: Repeated member field for the selected response.

    Returns:
        The protobuf sequence of member entries.
    """
    visibility = blob(23, integer(1, 0) + integer(2, 0))
    return b"".join(blob(tag,
                         integer(1, role["id"]) + blob(2, role["name"].encode("utf-8"))
                         + integer(3, role["profession"]) + integer(4, role["level"])
                         + integer(9, job) + integer(11, role["sex"]) + visibility)
                    for role, job in zip(roles, (CHIEF_JOB, MEMBER_JOB)))


class GuildAuthorityHandler(GameHandler):
    REQUESTS = (REQUEST_GUILD_INFO, REQUEST_MEMBER_LIST, CHANGE_AUTHORITY)

    def reply(self, message, body):
        """Enable the native guild menu only for an opted-in author profile."""
        if (message == GAME_CONFIG and self.server.guild_menu
                and all(field != OPEN_GUILD for field, _ in scalar_fields(body))):
            body += integer(OPEN_GUILD, 1)
        return super().reply(message, body)

    def write_wire_frame(self, message, body):
        """Serialize fixture delivery with the recipient's HTTP membership changes."""
        if not isinstance(message, GuildAuthorityFrame):
            return super().write_wire_frame(message, body)
        with self.account.lock, self.send_lock:
            if (self.role_selection_pending or not self.owns_scene_player(message.player)
                    or not self.server.has_guild_membership(message.player.role["id"], message.guild_id)):
                return
            super().write_wire_frame(message.wire_id, body)

    def dispatch(self, message, body, *, sequence=None):
        """Route the scoped native guild requests from the current ready role."""
        if (message not in self.REQUESTS
                or (message == REQUEST_GUILD_INFO
                    and self.server.guild_alliance_propose and self.server.guild_alliance_accept)):
            return super().dispatch(message, body, sequence=sequence)
        if not self.owns_scene_player(self.scene_player):
            return
        payload = transform(body, self.nonce)
        if message == CHANGE_AUTHORITY:
            self.change_member_authority(payload)
        elif not payload:
            self.send_authored_guild_view(message)

    def publish_guild_chat_membership(self, guild_id, *, alliance_fields=b""):
        """Refresh the authored guild view while retaining the ordinary fallback.

        Args:
            guild_id: Confirmed local guild ID, or None without membership.
            alliance_fields: Optional encoded ally ID and name for this guild.
        """
        if guild_id is not None and self.send_authored_guild_view(
            REQUEST_GUILD_INFO, expected_guild_id=guild_id, alliance_fields=alliance_fields,
        ):
            return
        super().publish_guild_chat_membership(guild_id, alliance_fields=alliance_fields)

    def send_authored_guild_view(self, request, *, expected_guild_id=None, alliance_fields=b""):
        """Send a private guild view or member list to one confirmed member.

        Args:
            request: Native request for guild info or its member list.
            expected_guild_id: Exact guild whose supplied fields may be included.
            alliance_fields: Optional encoded ally ID and name for the guild info.

        Returns:
            Whether the authored guild view was queued.
        """
        with closing(self.server.world.connect()) as database, database:
            database.execute("BEGIN")
            pair = authored_pair(database, self.role_id)
        if pair is None:
            return False
        guild, roles = pair
        if expected_guild_id is not None and guild["id"] != expected_guild_id:
            return False
        header = integer(1, guild["id"])
        if request == REQUEST_MEMBER_LIST:
            message, body = MEMBER_LIST, header + encode_roster(roles, 2)
        else:
            message = GUILD_INFO
            names = b"".join(blob(14, name) for name in JOB_NAMES)
            body = (header + blob(2, guild["name"].encode("utf-8")) + integer(3, guild["leader_id"])
                    + integer(4, 1) + encode_authority(roles[1]["can_invite"], 10)
                    + names + alliance_fields + encode_roster(roles, 47))
            self.guild_chat_membership_announced = True
        self.write_reply(GuildAuthorityFrame(message, self.scene_player, guild["id"]), body)
        return True

    def change_member_authority(self, payload):
        """Use the existing checked invitation right to grant or revoke Member JOIN.

        Args:
            payload: Native job number and complete mask in fields one and two.
        """
        try:
            fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0}))
            values = dict(fields)
            if len(fields) != 2 or values.get(1) != MEMBER_JOB or values.get(2) not in (0, JOIN):
                return
            member_mask = values[2]
            with closing(self.server.world.connect()) as database, database:
                database.execute("BEGIN IMMEDIATE")
                pair = authored_pair(database, self.role_id)
                if pair is None:
                    return
                guild, roles = pair
                local_guild.apply(database, self.role_id, self.account.id,
                                  {"action": "set_invite_permission", "target": roles[1]["id"],
                                   "allowed": member_mask == JOIN})
                current = local_guild.membership(database, roles[1]["id"])
                if current is None or current["can_invite"] != member_mask:
                    raise sqlite3.IntegrityError("Could not save the authored Member authority")
        except (IndexError, ValueError, RuleError):
            return
        except sqlite3.Error as error:
            record("game_guild_authority_failed", role_id=self.role_id, reason=type(error).__name__)
            return
        body = integer(1, guild["id"]) + encode_authority(member_mask, 2)
        peers = self.server.team_peers()
        for role in roles:
            if target := peers.get(role["id"]):
                peer, player = target
                peer.write_reply(GuildAuthorityFrame(UPDATE_AUTHORITY, player, guild["id"]), body)


class GuildAuthorityServer(GlobalGameServer):
    def __init__(self, *args, guild_menu=False, **kwargs):
        """Opt into the authored two-role guild profile on this server only."""
        super().__init__(*args, **kwargs)
        self.guild_menu = guild_menu
        self.RequestHandlerClass = GuildAuthorityHandler
