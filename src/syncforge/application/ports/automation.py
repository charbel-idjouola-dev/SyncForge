"""What the operating system offers for running SyncForge without anyone (D07-c, D10.7).

On Windows: the Task Scheduler (the automatic pass, every 6 hours and at logon) and
the "start with Windows" entry of the user. Elsewhere both say they are unavailable:
never simulated (D10.1).
"""

from typing import Protocol

from syncforge.application.errors import SyncForgeError


class TaskScheduler(Protocol):
    @property
    def available(self) -> bool: ...

    def present(self) -> bool:
        """The automatic pass of SyncForge is registered."""
        ...

    def create(self) -> None:
        """Register it (replaces an existing one). Raises ``SyncForgeError`` on failure."""
        ...

    def remove(self) -> None: ...


class StartupEntry(Protocol):
    @property
    def available(self) -> bool: ...

    def enabled(self) -> bool: ...

    def enable(self) -> None:
        """SyncForge starts at logon, near the clock only."""
        ...

    def disable(self) -> None: ...


class Unavailable:
    """Outside Windows: nothing to register."""

    available = False

    def present(self) -> bool:
        return False

    def enabled(self) -> bool:
        return False

    def create(self) -> None:
        raise SyncForgeError("Possible seulement sous Windows.")

    remove = enable = disable = create
