"""Domain errors: violations of SyncForge's own rules.

Technical failures (missing drive, write error, full disk) are not domain errors:
they are application errors, see ``syncforge.application.errors``.
"""


class DomainError(Exception):
    """Base class for domain rule violations."""


class InvalidLogicalPathError(DomainError):
    """A logical path is malformed or unsafe."""


class InvalidEntityStateError(DomainError):
    """A domain object would be created with inconsistent data."""
