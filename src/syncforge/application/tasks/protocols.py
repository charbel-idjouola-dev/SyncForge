"""Contracts for task management."""

from typing import Protocol

from syncforge.application.tasks.models import Task, TaskProgress
from syncforge.domain.enums import TaskKind
from syncforge.domain.identifiers import TaskId


class CancellationToken(Protocol):
    """Read by an engine to know whether it should stop as soon as it safely can."""

    @property
    def is_cancellation_requested(self) -> bool: ...


class TaskManager(Protocol):
    """Creates tasks and moves them through their lifecycle.

    State changes only happen through the named methods below, never by writing
    a state directly, so that every transition is checked.
    """

    def create(self, kind: TaskKind) -> Task: ...

    def get(self, task_id: TaskId) -> Task: ...

    def start(self, task_id: TaskId) -> Task: ...

    def report_progress(self, task_id: TaskId, progress: TaskProgress) -> Task: ...

    def request_cancellation(self, task_id: TaskId) -> Task: ...

    def confirm_cancellation(self, task_id: TaskId) -> Task: ...

    def succeed(self, task_id: TaskId) -> Task: ...

    def fail(self, task_id: TaskId, error_message: str) -> Task: ...

    def cancellation_token(self, task_id: TaskId) -> CancellationToken: ...
