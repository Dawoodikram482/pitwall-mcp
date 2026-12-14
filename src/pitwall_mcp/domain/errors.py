"""Anticipated failures.

The server turns each into an MCP tool error whose message tells the model what went wrong
and what to do next.
"""


class F1DataError(Exception):
    """Base class: the message is shown to the model as is."""


class NotFoundError(F1DataError):
    """A session or driver that does not exist."""


class NoDataError(F1DataError):
    """The session exists but its data is not loaded."""


class InvalidRequestError(F1DataError):
    """Arguments that are valid on their own but not together (e.g. from_lap > to_lap)."""
