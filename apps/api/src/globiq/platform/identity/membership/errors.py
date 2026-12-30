"""How an owner refuses. A leaf module: the authorization package raises these too."""
from contextlib import contextmanager

from django.db import DatabaseError


class Denied(Exception):
    pass


class SessionEnded(Denied):
    """The session or its account ended, perhaps while the command waited for a lock."""


class Conflict(Exception):
    pass


class AuthorityUnavailable(DatabaseError):
    """The current authority cannot be read or is ambiguous. Never a permission.

    A database error, so that every owner answers it with its own outage and rolls back.
    """


@contextmanager
def private_lookup():
    """Only around selector-dependent reads, never the effect, receipt, audit or commit."""
    try:
        yield
    except DatabaseError:
        raise Denied from None
