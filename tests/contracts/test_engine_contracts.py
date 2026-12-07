"""Engines are plugged in through contracts, checked here by the type checker."""

from dataclasses import dataclass

from syncforge.application.ports.engines import (
    BackupEngine,
    EngineResult,
    IntegrityEngine,
    RestorationEngine,
    SynchronizationEngine,
)
from syncforge.application.tasks.manager import InMemoryTaskManager
from syncforge.application.tasks.protocols import CancellationToken
from syncforge.domain.enums import TaskKind
from syncforge.domain.identifiers import OperationId, TaskId, new_operation_id


@dataclass(frozen=True)
class DummyResult:
    operation_id: OperationId
    task_id: TaskId


class DummyEngine:
    """Smallest object satisfying every engine contract: it stops if asked to."""

    def __init__(self) -> None:
        self.stopped_early = False

    def execute(self, task_id: TaskId, cancellation: CancellationToken) -> EngineResult:
        if cancellation.is_cancellation_requested:
            self.stopped_early = True
        return DummyResult(operation_id=new_operation_id(), task_id=task_id)


def test_dummy_engine_satisfies_all_contracts() -> None:
    engines: tuple[BackupEngine, SynchronizationEngine, RestorationEngine, IntegrityEngine] = (
        DummyEngine(),
        DummyEngine(),
        DummyEngine(),
        DummyEngine(),
    )
    assert len(engines) == 4


def test_engine_reads_the_cancellation_token() -> None:
    manager = InMemoryTaskManager()
    task = manager.create(TaskKind.BACKUP)
    manager.start(task.id)
    manager.request_cancellation(task.id)
    engine = DummyEngine()
    backup: BackupEngine = engine
    result = backup.execute(task.id, manager.cancellation_token(task.id))
    assert result.task_id == task.id
    assert engine.stopped_early
