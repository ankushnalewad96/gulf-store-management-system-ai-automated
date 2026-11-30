"""Business logic. Every service takes a sqlite3 connection and has no UI code."""


class ServiceError(Exception):
    """A user-facing error (bad input, permission denied, not enough stock...)."""
