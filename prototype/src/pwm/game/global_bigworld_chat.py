"""Configure public text chat and optional delivery between local worlds."""

import os
import socket
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from pwm.protocol.catalog import command_type
from pwm.protocol.global_wire import GAME_CONFIG, HEADER, MAX_FRAME

CHANNEL = 22
SYNC_WORLD_INFO = 12508
OPEN_CHANNEL = 2207
MINIMUM_SERVER_LEVEL = 2208
MINIMUM_ROLE_LEVEL = 2209
SERVER_LEVEL = 79


class LocalRelay:
    """Exchange transient messages between trusted processes on the same host."""

    def __init__(self, directory, world_id, peers):
        """Bind one endpoint in the operator's private directory.

        Args:
            directory: Existing directory accessible only to the current user.
            world_id: Local endpoint identifier.
            peers: Other world IDs allowed to exchange messages.

        Raises:
            ValueError: The directory is shared or Unix datagrams are unavailable.
            OSError: The local endpoint cannot be bound.
        """
        if os.name != "posix" or not hasattr(socket, "AF_UNIX"):
            raise ValueError("BigWorld relay requires Unix sockets")
        root = Path(directory).resolve(strict=True)
        info = root.stat()
        if not root.is_dir() or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("BigWorld relay requires a private directory owned by the current user")
        self.path = root / f"{world_id}.sock"
        self.peers = {str(root / f"{peer}.sock") for peer in peers}
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            self.socket.setblocking(False)
            self.socket.bind(str(self.path))
        except OSError:
            self.socket.close()
            raise

    def send(self, message):
        """Forward accepted text without waiting for offline or busy peers.

        Args:
            message: Encoded public message for the other local worlds.
        """
        for peer in self.peers:
            with suppress(OSError):
                self.socket.sendto(message, peer)

    def receive(self):
        """Limit work per server tick so chat cannot starve the other timers.

        Yields:
            Messages from configured peers only.
        """
        for _ in range(32):
            try:
                message, sender = self.socket.recvfrom(MAX_FRAME)
            except BlockingIOError:
                break
            if sender in self.peers:
                yield message

    def close(self):
        """Release only this world's endpoint on shutdown."""
        if self.socket.fileno() != -1:
            self.socket.close()
            self.path.unlink(missing_ok=True)


@dataclass(frozen=True)
class BigWorldChat:
    server_level: int
    minimum_server_level: int
    minimum_role_level: int
    cooldown_seconds: int
    world_info: bytes = b""
    relay_directory: str | None = None
    peers: tuple[int, ...] = ()

    @classmethod
    def parse(cls, config, *, world_id):
        """Validate the authored values used by the client and the local sender gate.

        Args:
            config: Levels, cooldown, optional worlds and relay directory, or None to disable the channel.
            world_id: ID of the local world whose roles will receive the list.

        Returns:
            A validated chat profile, or None when disabled.

        Raises:
            ValueError: A field is missing or outside the client's integer range.
        """
        if config is None:
            return None
        level_fields = {"server_level", "minimum_server_level", "minimum_role_level", "cooldown_seconds"}
        if (
            not isinstance(config, dict)
            or config.keys() - {"worlds", "relay_directory", "relay_peers"} != level_fields
            or any(type(config[name]) is not int or not 0 <= config[name] < 2**31 for name in level_fields)
        ):
            raise ValueError(
                "BigWorld chat requires server_level, minimum_server_level, minimum_role_level, "
                "and cooldown_seconds as nonnegative integers"
            )
        names = {}
        world_info = b""
        if "worlds" in config:
            entries = config["worlds"]
            if not isinstance(entries, list) or not all(
                isinstance(entry, dict)
                and entry.keys() == {"id", "name"}
                and type(entry["id"]) is int
                and 0 < entry["id"] < 2**31
                and isinstance(entry["name"], str)
                and entry["name"].strip()
                for entry in entries
            ):
                raise ValueError("BigWorld worlds must be a list of positive IDs and nonempty names")
            names = {entry["id"]: entry["name"] for entry in entries}
            if len(names) != len(entries) or world_id not in names:
                raise ValueError("BigWorld worlds must include the local world and use distinct IDs")
            local = names[world_id]
            world_info = command_type(SYNC_WORLD_INFO)(
                f1=list(names.values()), f2=local, f3=local, f4=list(names)
            ).SerializeToString()
            if len(world_info) + HEADER.size > MAX_FRAME:
                raise ValueError("BigWorld world list exceeds the packet size limit")
        directory = config.get("relay_directory")
        peers = tuple(peer for peer in names if peer != world_id)
        if directory is not None and (not isinstance(directory, str) or not directory.strip() or not peers):
            raise ValueError("BigWorld relay requires a directory and at least one other world")
        if "relay_peers" in config:
            selected = config["relay_peers"]
            if (
                not isinstance(selected, list)
                or any(type(peer) is not int or peer == world_id or peer not in names for peer in selected)
                or len(set(selected)) != len(selected)
                or (selected and directory is None)
            ):
                raise ValueError("relay_peers requires distinct remote world IDs and a relay directory")
            peers = tuple(selected)
            if not peers:
                directory = None
        return cls(
            **{name: config[name] for name in level_fields},
            world_info=world_info,
            relay_directory=directory,
            peers=peers,
        )

    def config_packet(self):
        """Encode the channel switch and the two minimum levels for the client.

        Returns:
            Fields to append to the current game configuration message.
        """
        return command_type(GAME_CONFIG)(
            f2207=True, f2208=self.minimum_server_level, f2209=self.minimum_role_level
        ).SerializeToString()
