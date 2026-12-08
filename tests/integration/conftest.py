"""Fixtures of the integration tests."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.integration.lab_world import Session

from syncforge.infrastructure.catalog.database import open_catalog


@pytest.fixture
def lab(tmp_path: Path) -> Iterator[Session]:
    catalog = open_catalog(tmp_path / "lab.sqlite3", application_version="0.3.0")
    yield Session(catalog, tmp_path / "protection")
    catalog.close()
