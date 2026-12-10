import contextlib
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from opengeodeweb_microservice.database import background_task
from opengeodeweb_microservice.database.background_task import BackgroundTask
from opengeodeweb_microservice.database.connection import (
    close_database,
    get_session,
    init_database,
)
from opengeodeweb_microservice.database.data import Data

if TYPE_CHECKING:
    from collections.abc import Generator, Iterator

DB_PATH = Path(__file__).parent / "test_project.db"


@pytest.fixture(scope="session", autouse=True)
def setup_database() -> Generator[None]:
    init_database(DB_PATH)
    yield
    _cleanup_database(DB_PATH)


def _cleanup_database(db_path: Path) -> None:
    close_database()
    with contextlib.suppress(PermissionError):
        db_path.unlink(missing_ok=True)


@pytest.fixture(autouse=True)
def clean_database() -> Generator[None]:
    with get_session() as session:
        session.query(Data).delete()
        session.query(BackgroundTask).delete()
        session.commit()
        yield
        session.rollback()


@pytest.fixture
def reopen_database() -> Generator[None]:
    """Reopen the database of the session after a test that closes or replaces it"""
    yield
    close_database()
    init_database(DB_PATH)


@pytest.fixture
def short_timeout_sessions(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """New sessions of the module with a short busy timeout, yields the database path"""
    db_path = get_session().get_bind().engine.url.database
    assert db_path is not None
    # Short busy timeout: fail fast instead of waiting the default 5 s
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"timeout": 0.1})
    monkeypatch.setattr(background_task, "new_session", lambda: Session(engine))
    yield Path(db_path)
    engine.dispose()
