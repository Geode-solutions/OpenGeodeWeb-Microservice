from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import create_engine, inspect, select

from opengeodeweb_microservice.database.background_task import BackgroundTask
from opengeodeweb_microservice.database.base import Base
from opengeodeweb_microservice.database.connection import get_session

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from sqlalchemy.orm import Session

DATA_ID = "a" * 32
OTHER_DATA_ID = "b" * 32
OWNER = "owner-process"


def start_committed(data_id: str) -> str:
    task_id = BackgroundTask.start(data_id, "save_native", OWNER).id
    get_session().commit()
    return task_id


def committed_row(task_id: str) -> BackgroundTask | None:
    session = get_session()
    session.expire_all()
    return session.get(BackgroundTask, task_id)


def set_updated_at(task_id: str, updated_at: float) -> None:
    session = get_session()
    row = session.get(BackgroundTask, task_id)
    assert row is not None
    row.updated_at = updated_at
    session.commit()


def table_names(db_path: Path) -> list[str]:
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        return sorted(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def datas_only_database(db_path: Path) -> None:
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.tables["datas"].create(engine)
    engine.dispose()
    assert table_names(db_path) == ["datas"]


def task_rows(session: Session) -> list[tuple[str, str, str | None]]:
    rows = session.scalars(select(BackgroundTask)).all()
    return [(row.id, row.state, row.error) for row in rows]


def task_ids(tasks: list[BackgroundTask]) -> set[str]:
    return {task.id for task in tasks}


def in_calling_thread[T](function: Callable[[], T]) -> T:
    return function()


def in_worker_thread[T](function: Callable[[], T]) -> T:
    with ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(function).result()


RUNNERS = [
    pytest.param(in_calling_thread, id="calling_thread"),
    pytest.param(in_worker_thread, id="worker_thread"),
]
