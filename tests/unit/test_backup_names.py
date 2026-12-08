"""Names of older versions (D08-c)."""

from datetime import UTC, datetime, timedelta, timezone

from syncforge.domain.paths import make_relative_path
from syncforge.engines.backup import version_path

AT = datetime(2026, 12, 8, 15, 30, 5, tzinfo=UTC)


def name(path: str, attempt: int = 1, at: datetime = AT) -> str:
    return str(version_path(make_relative_path(path), at, attempt))


def test_extension_stays_at_the_end() -> None:
    assert (
        name("Docs/report.pdf") == "SyncForge Versions/Docs/report.syncforge-v20261208-153005.pdf"
    )


def test_top_level_and_without_extension() -> None:
    assert name("README") == "SyncForge Versions/README.syncforge-v20261208-153005"
    assert name(".env") == "SyncForge Versions/.env.syncforge-v20261208-153005"


def test_only_the_last_extension_moves() -> None:
    assert (
        name("a/archive.tar.gz") == "SyncForge Versions/a/archive.tar.syncforge-v20261208-153005.gz"
    )


def test_collisions_get_a_number() -> None:
    assert name("x.txt", 2) == "SyncForge Versions/x.syncforge-v20261208-153005-2.txt"


def test_time_is_utc() -> None:
    benin = timezone(timedelta(hours=1))
    assert name("x.txt", at=datetime(2026, 12, 8, 16, 30, 5, tzinfo=benin)) == name("x.txt")
