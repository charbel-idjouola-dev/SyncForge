"""In-memory, synchronous task manager (reference implementation, no persistence).

Allowed transitions::

    CREATED    -> RUNNING                 start
    CREATED    -> CANCELLED               request_cancellation (never started)
    RUNNING    -> CANCELLING              request_cancellation
    RUNNING    -> SUCCEEDED | FAILED      succeed / fail
    CANCELLING -> CANCELLED               confirm_cancellation (engine stopped)
    CANCELLING -> SUCCEEDED | FAILED      the work ended before the engine saw
                                          the request: the real outcome is kept

SUCCEEDED, FAILED and CANCELLED are terminal: nothing can change them.
"""

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime

from syncforge.application.errors import InvalidTaskTransitionError, TaskNotFoundError
from syncforge.application.tasks.models import Task, TaskProgress
from syncforge.application.tasks.protocols import CancellationToken
from syncforge.domain.enums import TaskKind, TaskState
from syncforge.domain.identifiers import TaskId, new_task_id

Clock = Callable[[], datetime]

_ACTIVE = frozenset({TaskState.RUNNING, TaskState.CANCELLING})


def _utc_now() -> datetime:
    return datetime.now(UTC)


class _Token:
    def __init__(self, manager: InMemoryTaskManager, task_id: TaskId) -> None:
        self._manager = manager
        self._task_id = task_id

    @property
    def is_cancellation_requested(self) -> bool:
        state = self._manager.get(self._task_id).state
        return state in {TaskState.CANCELLING, TaskState.CANCELLED}


class InMemoryTaskManager:
    def __init__(self, clock: Clock = _utc_now) -> None:
        self._clock = clock
        self._tasks: dict[TaskId, Task] = {}

    def create(self, kind: TaskKind) -> Task:
        now = self._clock()
        task = Task(
            id=new_task_id(),
            kind=kind,
            state=TaskState.CREATED,
            progress=TaskProgress(),
            created_at=now,
            updated_at=now,
        )
        self._tasks[task.id] = task
        return task

    def get(self, task_id: TaskId) -> Task:
        try:
            return self._tasks[task_id]
        except KeyError:
            raise TaskNotFoundError(f"Unknown task: {task_id}.") from None

    def start(self, task_id: TaskId) -> Task:
        return self._move(task_id, {TaskState.CREATED}, TaskState.RUNNING)

    def report_progress(self, task_id: TaskId, progress: TaskProgress) -> Task:
        task = self.get(task_id)
        if task.state not in _ACTIVE:
            raise InvalidTaskTransitionError(
                f"Progress can only be reported on an active task, not {task.state}."
            )
        return self._store(replace(task, progress=progress, updated_at=self._clock()))

    def request_cancellation(self, task_id: TaskId) -> Task:
        task = self.get(task_id)
        if task.state is TaskState.CANCELLING:
            return task
        if task.state is TaskState.CREATED:
            return self._move(task_id, {TaskState.CREATED}, TaskState.CANCELLED)
        return self._move(task_id, {TaskState.RUNNING}, TaskState.CANCELLING)

    def confirm_cancellation(self, task_id: TaskId) -> Task:
        return self._move(task_id, {TaskState.CANCELLING}, TaskState.CANCELLED)

    def succeed(self, task_id: TaskId) -> Task:
        return self._move(task_id, _ACTIVE, TaskState.SUCCEEDED)

    def fail(self, task_id: TaskId, error_message: str) -> Task:
        if not error_message.strip():
            raise InvalidTaskTransitionError("A failure needs a non-empty error message.")
        return self._move(task_id, _ACTIVE, TaskState.FAILED, error_message=error_message)

    def cancellation_token(self, task_id: TaskId) -> CancellationToken:
        self.get(task_id)
        return _Token(self, task_id)

    def _move(
        self,
        task_id: TaskId,
        allowed_from: set[TaskState] | frozenset[TaskState],
        target: TaskState,
        *,
        error_message: str | None = None,
    ) -> Task:
        task = self.get(task_id)
        if task.state not in allowed_from:
            raise InvalidTaskTransitionError(f"Cannot go from {task.state} to {target}.")
        changed = replace(task, state=target, error_message=error_message, updated_at=self._clock())
        return self._store(changed)

    def _store(self, task: Task) -> Task:
        self._tasks[task.id] = task
        return task
