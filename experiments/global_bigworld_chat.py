"""Authored BigWorld text chat settings for a single local world."""

from dataclasses import dataclass

from global_wire import integer


CHANNEL = 22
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

    @classmethod
    def parse(cls, config):
        """Validate the authored values used by the client and the local sender gate.

        Args:
            config: Configured levels and cooldown, or None to disable the channel.

        Returns:
            A validated chat profile, or None when disabled.

        Raises:
            ValueError: A field is missing or outside the client's integer range.
        """
        if config is None:
            return None
        if (not isinstance(config, dict) or config.keys() != cls.__dataclass_fields__.keys()
                or any(type(value) is not int or not 0 <= value < 2**31 for value in config.values())):
            raise ValueError("BigWorld chat requires server_level, minimum_server_level, minimum_role_level, "
                             "and cooldown_seconds as nonnegative integers")
        return cls(**config)

    def config_packet(self):
        """Encode the channel switch and the two minimum levels for the client.

        Returns:
            Fields to append to the current game configuration message.
        """
        return (integer(OPEN_CHANNEL, 1) + integer(MINIMUM_SERVER_LEVEL, self.minimum_server_level)
                + integer(MINIMUM_ROLE_LEVEL, self.minimum_role_level))
