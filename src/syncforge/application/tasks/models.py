"""Task models: what a task is and how far it has progressed."""

from dataclasses import dataclass
from datetime import datetime

from syncforge.domain.enums import TaskKind, TaskState
from syncforge.domain.errors import InvalidEntityStateError
from syncforge.domain.identifiers import TaskId


@dataclass(frozen=True, slots=True)
class TaskProgress:
    """Progress in units (files, bytes...), not only as a percentage."""

    completed_units: int = 0
    total_units: int | None = None

    def __post_init__(self) -> None:
        if self.completed_units < 0:
            raise InvalidEntityStateError("Completed units cannot be negative.")
        if self.total_units is not None:
            if self.total_units < 0:
                raise InvalidEntityStateError("Total units cannot be negative.")
            if self.completed_units > self.total_units:
                raise InvalidEntityStateError("Completed units cannot exceed the total.")

    @property
    def percentage(self) -> float | None:
        """Percentage done, or ``None`` when the total is unknown or zero."""
        if not self.total_units:
            return None
        return self.completed_units / self.total_units * 100


@dataclass(frozen=True, slots=True)
class Task:
    """An immutable snapshot of a task. A change produces a new snapshot."""

    id: TaskId
    kind: TaskKind
    state: TaskState
    progress: TaskProgress
    created_at: datetime
    updated_at: datetime
    error_message: str | None = None

    def __post_init__(self) -> None:
        if (self.state is TaskState.FAILED) != (self.error_message is not None):
            raise InvalidEntityStateError(
                "A failed task needs an error message, and only a failed task has one."
            )
