"""Adapt one authored Chief/Member guild to the native JOIN authority packets."""

import sqlite3
from dataclasses import dataclass

from pwm.db.roles import levels, participants
from pwm.game import local_guild
from pwm.game.global_game import GAME_CONFIG, GUILD_INFO, OPEN_GUILD, GameHandler, GlobalGameServer, ScenePlayer, record
from pwm.game.local_rules import RuleError
from pwm.protocol.catalog import command_type, response, unsigned_arguments
from pwm.protocol.global_wire import transform

REQUEST_GUILD_INFO = 11369
REQUEST_MEMBER_LIST = 12274
MEMBER_LIST = 12572
CHANGE_AUTHORITY = 12551
UPDATE_AUTHORITY = 12526
CHIEF_JOB = 0
MEMBER_JOB = 4
JOIN = 1
JOB_NAMES = ("Chief", "Vice Chief", "Tangzhu", "Elite", "Member", "Reserve")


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
    members = {member["id"]: member["can_invite"] for member in local_guild.members(database, guild["id"])}
    chief = guild["leader_id"]
    if len(members) != 2 or chief not in members:
        return None
    profiles = participants(database, members)
    if profiles.keys() != members.keys():
        return None
    ranks = levels(database, members)
    ordered = sorted(members, key=lambda member: member != chief)
    return guild, [dict(profiles[role], level=ranks.get(role, 1), can_invite=members[role]) for role in ordered]


def authority(member_mask):
    """Supply the authored JOIN-only permission for all six wire job slots."""
    return JOIN, 0, 0, 0, member_mask, 0


def roster(roles):
    """Build the public Chief and Member rows with explicit visibility settings."""
    return [
        dict(
            f1=role["id"],
            f2=role["name"],
            f3=role["profession"],
            f4=role["level"],
            f9=job,
            f11=role["sex"],
            f23=dict(f1=False, f2=0),
        )
        for role, job in zip(roles, (CHIEF_JOB, MEMBER_JOB), strict=True)
    ]


class GuildAuthorityHandler(GameHandler):
    REQUESTS = (REQUEST_GUILD_INFO, REQUEST_MEMBER_LIST, CHANGE_AUTHORITY)

    def reply(self, message, body, **kwargs):
        """Enable the native guild menu only for an opted-in author profile."""
        if message == GAME_CONFIG and self.server.guild_menu:
            options = command_type(GAME_CONFIG).FromString(body)
            if not options.HasField(f"f{OPEN_GUILD}"):
                setattr(options, f"f{OPEN_GUILD}", True)
                body = response(message, options)
        return super().reply(message, body, **kwargs)

    def write_wire_frame(self, message, body):
        """Serialize fixture delivery with the recipient's HTTP membership changes."""
        if not isinstance(message, GuildAuthorityFrame):
            return super().write_wire_frame(message, body)
        with self.account.lock, self.send_lock:
            if (
                self.role_selection_pending
                or not self.owns_scene_player(message.player)
                or not self.server.has_guild_membership(message.player.role["id"], message.guild_id)
            ):
                return
            super().write_wire_frame(message.wire_id, body)

    def dispatch(self, message, body, *, sequence=None):
        """Route the scoped native guild requests from the current ready role."""
        if message not in self.REQUESTS or (
            message == REQUEST_GUILD_INFO and self.server.guild_alliance_propose and self.server.guild_alliance_accept
        ):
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
            REQUEST_GUILD_INFO,
            expected_guild_id=guild_id,
            alliance_fields=alliance_fields,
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
        with self.server.world.transaction() as database:
            pair = authored_pair(database, self.role_id)
        if pair is None:
            return False
        guild, roles = pair
        if expected_guild_id is not None and guild["id"] != expected_guild_id:
            return False
        if request == REQUEST_MEMBER_LIST:
            message = MEMBER_LIST
            snapshot = command_type(MEMBER_LIST)(f1=guild["id"], f2=roster(roles))
        else:
            message = GUILD_INFO
            snapshot = command_type(GUILD_INFO)(
                f1=guild["id"],
                f2=guild["name"],
                f3=guild["leader_id"],
                f4=1,
                f10=authority(roles[1]["can_invite"]),
                f14=JOB_NAMES,
                f47=roster(roles),
            )
            snapshot.MergeFromString(alliance_fields)
            self.guild_chat_membership_announced = True
        self.write_reply(GuildAuthorityFrame(message, self.scene_player, guild["id"]), response(message, snapshot))
        return True

    def change_member_authority(self, payload):
        """Use the existing checked invitation right to grant or revoke Member JOIN.

        Args:
            payload: Native job number and complete mask in fields one and two.
        """
        change = unsigned_arguments(CHANGE_AUTHORITY, payload, 2)
        if change not in ((MEMBER_JOB, 0), (MEMBER_JOB, JOIN)):
            return
        member_mask = change[1]
        try:
            with self.server.world.transaction(write=True) as database:
                pair = authored_pair(database, self.role_id)
                if pair is None:
                    return
                guild, roles = pair
                local_guild.apply(
                    database,
                    self.role_id,
                    self.account.id,
                    {"action": "set_invite_permission", "target": roles[1]["id"], "allowed": member_mask == JOIN},
                )
                current = local_guild.membership(database, roles[1]["id"])
                if current is None or current["can_invite"] != member_mask:
                    raise sqlite3.IntegrityError("Could not save the authored Member authority")
        except RuleError:
            return
        except sqlite3.Error as error:
            record("game_guild_authority_failed", role_id=self.role_id, reason=type(error).__name__)
            return
        reply = command_type(UPDATE_AUTHORITY)(f1=guild["id"], f2=authority(member_mask))
        body = response(UPDATE_AUTHORITY, reply)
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
