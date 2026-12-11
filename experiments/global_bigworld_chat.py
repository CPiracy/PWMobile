"""Authored BigWorld text chat settings for a single local world."""

from dataclasses import dataclass

from global_wire import HEADER, MAX_FRAME, blob, integer


CHANNEL = 22
SYNC_WORLD_INFO = 12508
OPEN_CHANNEL = 2207
MINIMUM_SERVER_LEVEL = 2208
MINIMUM_ROLE_LEVEL = 2209
SERVER_LEVEL = 79


@dataclass(frozen=True)
class BigWorldChat:
    server_level: int
    minimum_server_level: int
    minimum_role_level: int
    cooldown_seconds: int
    world_info: bytes = b""

    @classmethod
    def parse(cls, config, *, world_id):
        """Validate the authored values used by the client and the local sender gate.

        Args:
            config: Configured levels, cooldown and optional world list, or None to disable the channel.
            world_id: ID of the local world whose roles will receive the list.

        Returns:
            A validated chat profile, or None when disabled.

        Raises:
            ValueError: A field is missing or outside the client's integer range.
        """
        if config is None:
            return None
        level_fields = {"server_level", "minimum_server_level", "minimum_role_level", "cooldown_seconds"}
        if (not isinstance(config, dict) or config.keys() - {"worlds"} != level_fields
                or any(type(config[name]) is not int or not 0 <= config[name] < 2**31 for name in level_fields)):
            raise ValueError("BigWorld chat requires server_level, minimum_server_level, minimum_role_level, "
                             "and cooldown_seconds as nonnegative integers")
        world_info = b""
        if "worlds" in config:
            entries = config["worlds"]
            if not isinstance(entries, list) or not all(
                isinstance(entry, dict) and entry.keys() == {"id", "name"}
                and type(entry["id"]) is int and 0 < entry["id"] < 2**31
                and isinstance(entry["name"], str) and entry["name"].strip()
                for entry in entries
            ):
                raise ValueError("BigWorld worlds must be a list of positive IDs and nonempty names")
            names = {entry["id"]: entry["name"].encode("utf-8") for entry in entries}
            if len(names) != len(entries) or world_id not in names:
                raise ValueError("BigWorld worlds must include the local world and use distinct IDs")
            local = names[world_id]
            world_info = (b"".join(blob(1, name) for name in names.values())
                          + blob(2, local) + blob(3, local)
                          + b"".join(integer(4, ident) for ident in names))
            if len(world_info) + HEADER.size > MAX_FRAME:
                raise ValueError("BigWorld world list exceeds the packet size limit")
        return cls(**{name: config[name] for name in level_fields}, world_info=world_info)

    def config_packet(self):
        """Encode the channel switch and the two minimum levels for the client.

        Returns:
            Fields to append to the current game configuration message.
        """
        return (integer(OPEN_CHANNEL, 1) + integer(MINIMUM_SERVER_LEVEL, self.minimum_server_level)
                + integer(MINIMUM_ROLE_LEVEL, self.minimum_role_level))
