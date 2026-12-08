"""Contracts of the four future engines.

Only the contracts exist in J01: no engine is implemented yet. They will be
enriched (operation plans, human validations, detailed results) when each engine
is specified.
"""

from typing import Protocol

from syncforge.application.tasks.protocols import CancellationToken
from syncforge.domain.identifiers import OperationId, TaskId


class EngineResult(Protocol):
    @property
    def operation_id(self) -> OperationId: ...

    @property
    def task_id(self) -> TaskId: ...


class BackupEngine(Protocol):
    def execute(self, task_id: TaskId, cancellation: CancellationToken) -> EngineResult: ...


class SynchronizationEngine(Protocol):
    def execute(self, task_id: TaskId, cancellation: CancellationToken) -> EngineResult: ...


class RestorationEngine(Protocol):
    def execute(self, task_id: TaskId, cancellation: CancellationToken) -> EngineResult: ...


class IntegrityEngine(Protocol):
    def execute(self, task_id: TaskId, cancellation: CancellationToken) -> EngineResult: ...
