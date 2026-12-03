"""Errors shared by local world and group rules."""


class RuleError(ValueError):
    def __init__(self, error, status=409):
        super().__init__(error)
        self.status = status


def require(condition, error, status=409):
    if not condition:
        raise RuleError(error, status)
