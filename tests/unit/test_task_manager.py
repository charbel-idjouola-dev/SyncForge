"""Task lifecycle: only the allowed transitions are possible."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest

from syncforge.application.errors import InvalidTaskTransitionError, TaskNotFoundError
from syncforge.application.tasks.manager import InMemoryTaskManager
from syncforge.application.tasks.models import TaskProgress
from syncforge.domain.enums import TaskKind, TaskState
from syncforge.domain.errors import InvalidEntityStateError
from syncforge.domain.identifiers import new_task_id


def fake_clock() -> Callable[[], datetime]:
    current = datetime(2026, 12, 7, tzinfo=UTC)

    def tick() -> datetime:
        nonlocal current
        current += timedelta(seconds=1)
        return current

    return tick


@pytest.fixture
def manager() -> InMemoryTaskManager:
    return InMemoryTaskManager(clock=fake_clock())


def test_new_task_is_created(manager: InMemoryTaskManager) -> None:
    task = manager.create(TaskKind.BACKUP)
    assert task.state is TaskState.CREATED
    assert task.progress == TaskProgress()
    assert manager.get(task.id) == task


def test_unknown_task_is_an_explicit_error(manager: InMemoryTaskManager) -> None:
    with pytest.raises(TaskNotFoundError):
        manager.get(new_task_id())


def test_successful_run(manager: InMemoryTaskManager) -> None:
    task = manager.create(TaskKind.BACKUP)
    started = manager.start(task.id)
    progressed = manager.report_progress(task.id, TaskProgress(3, 10))
    done = manager.succeed(task.id)
    assert started.state is TaskState.RUNNING
    assert progressed.progress.percentage == pytest.approx(30.0)  # pyright: ignore[reportUnknownMemberType]
    assert done.state is TaskState.SUCCEEDED
    assert done.updated_at > task.created_at


def test_failure_keeps_the_message(manager: InMemoryTaskManager) -> None:
    task = manager.create(TaskKind.RESTORATION)
    manager.start(task.id)
    failed = manager.fail(task.id, "Drive disconnected")
    assert failed.state is TaskState.FAILED
    assert failed.error_message == "Drive disconnected"


def test_failure_needs_a_message(manager: InMemoryTaskManager) -> None:
    task = manager.create(TaskKind.BACKUP)
    manager.start(task.id)
    with pytest.raises(InvalidTaskTransitionError):
        manager.fail(task.id, "   ")


def test_cancelling_a_task_that_never_started(manager: InMemoryTaskManager) -> None:
    task = manager.create(TaskKind.BACKUP)
    assert manager.request_cancellation(task.id).state is TaskState.CANCELLED


def test_cancellation_is_requested_then_confirmed(manager: InMemoryTaskManager) -> None:
    task = manager.create(TaskKind.SYNCHRONIZATION)
    token = manager.cancellation_token(task.id)
    manager.start(task.id)
    assert token.is_cancellation_requested is False

    requested = manager.request_cancellation(task.id)
    assert requested.state is TaskState.CANCELLING  # requested, not yet cancelled
    assert token.is_cancellation_requested is True
    assert manager.request_cancellation(task.id).state is TaskState.CANCELLING  # idempotent

    assert manager.confirm_cancellation(task.id).state is TaskState.CANCELLED


def test_work_finished_before_cancellation_was_seen(manager: InMemoryTaskManager) -> None:
    task = manager.create(TaskKind.BACKUP)
    manager.start(task.id)
    manager.request_cancellation(task.id)
    assert manager.succeed(task.id).state is TaskState.SUCCEEDED


@pytest.mark.parametrize("finish", ["succeed", "fail", "cancel"])
def test_terminal_states_are_frozen(manager: InMemoryTaskManager, finish: str) -> None:
    task = manager.create(TaskKind.BACKUP)
    manager.start(task.id)
    if finish == "succeed":
        manager.succeed(task.id)
    elif finish == "fail":
        manager.fail(task.id, "error")
    else:
        manager.request_cancellation(task.id)
        manager.confirm_cancellation(task.id)

    for attempt in (
        lambda: manager.start(task.id),
        lambda: manager.succeed(task.id),
        lambda: manager.fail(task.id, "again"),
        lambda: manager.request_cancellation(task.id),
        lambda: manager.confirm_cancellation(task.id),
        lambda: manager.report_progress(task.id, TaskProgress(1, 1)),
    ):
        with pytest.raises(InvalidTaskTransitionError):
            attempt()


def test_cannot_finish_a_task_that_never_started(manager: InMemoryTaskManager) -> None:
    task = manager.create(TaskKind.BACKUP)
    with pytest.raises(InvalidTaskTransitionError):
        manager.succeed(task.id)
    with pytest.raises(InvalidTaskTransitionError):
        manager.confirm_cancellation(task.id)


def test_progress_is_only_reported_on_active_tasks(manager: InMemoryTaskManager) -> None:
    task = manager.create(TaskKind.BACKUP)
    with pytest.raises(InvalidTaskTransitionError):
        manager.report_progress(task.id, TaskProgress(1, 2))


@pytest.mark.parametrize(("completed", "total"), [(-1, None), (0, -1), (5, 4)])
def test_invalid_progress_is_refused(completed: int, total: int | None) -> None:
    with pytest.raises(InvalidEntityStateError):
        TaskProgress(completed, total)


def test_percentage_unknown_without_total() -> None:
    assert TaskProgress(5).percentage is None
    assert TaskProgress(0, 0).percentage is None
