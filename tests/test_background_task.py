import sqlite3
import time
from pathlib import Path
from typing import TYPE_CHECKING, get_args

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from opengeodeweb_microservice.database import background_task
from opengeodeweb_microservice.database.background_task import (
    BackgroundTask,
    BackgroundTaskKind,
    BackgroundTaskState,
)
from opengeodeweb_microservice.database.base import Base
from opengeodeweb_microservice.database.connection import (
    DatabaseNotInitializedError,
    close_database,
    get_session,
    init_database,
)
from tests.background_task_helpers import (
    DATA_ID,
    OTHER_DATA_ID,
    OWNER,
    RUNNERS,
    committed_row,
    in_worker_thread,
    set_updated_at,
    start_committed,
    table_names,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


def _rows(session: Session) -> list[tuple[str, str, str | None]]:
    rows = session.scalars(select(BackgroundTask)).all()
    return [(row.id, row.state, row.error) for row in rows]


def _ids(tasks: list[BackgroundTask]) -> set[str]:
    return {task.id for task in tasks}


def test_background_task_types() -> None:
    assert get_args(BackgroundTaskKind) == ("save_native", "save_light_viewable")
    assert get_args(BackgroundTaskState) == ("pending", "failed")


@pytest.mark.usefixtures("clean_database")
def test_background_task_start_creates_pending_row() -> None:
    before = time.time()
    task = BackgroundTask.start(DATA_ID, "save_native", OWNER)
    assert len(task.id) == 32
    assert int(task.id, 16) >= 0
    assert task.data_id == DATA_ID
    assert task.kind == "save_native"
    assert task.owner == OWNER
    assert task.state == "pending"
    assert task.error is None
    assert before <= task.updated_at <= time.time()
    session = get_session()
    session.commit()
    session.expire_all()
    row = session.get(BackgroundTask, task.id)
    assert row is not None
    assert row.owner == OWNER


@pytest.mark.usefixtures("clean_database")
def test_background_task_owner_is_required() -> None:
    session = get_session()
    session.add(
        BackgroundTask(data_id=DATA_ID, kind="save_native", state="pending", updated_at=1.0)
    )
    with pytest.raises(IntegrityError):
        session.flush()


@pytest.mark.usefixtures("clean_database")
def test_background_task_start_again_replaces_row() -> None:
    first = BackgroundTask.start(DATA_ID, "save_native", OWNER)
    first_id = first.id
    second = BackgroundTask.start(DATA_ID, "save_native", OWNER)
    assert second.id != first_id

    failed_id = start_committed(DATA_ID)
    BackgroundTask.record_failed(failed_id, "error")
    third = BackgroundTask.start(DATA_ID, "save_native", "other-owner")
    get_session().commit()
    assert third.id not in {first_id, second.id, failed_id}
    assert _rows(get_session()) == [(third.id, "pending", None)]
    assert third.owner == "other-owner"


@pytest.mark.usefixtures("clean_database")
def test_background_tasks_of_other_kinds_are_kept_and_read_apart() -> None:
    native = BackgroundTask.start(DATA_ID, "save_native", OWNER)
    light = BackgroundTask.start(DATA_ID, "save_light_viewable", OWNER)
    get_session().commit()
    assert _ids(BackgroundTask.read_committed("save_native", [DATA_ID])) == {native.id}
    assert _ids(BackgroundTask.read_committed("save_light_viewable", [DATA_ID])) == {light.id}


@pytest.mark.usefixtures("clean_database")
def test_background_task_is_unique_per_data_and_kind() -> None:
    task = BackgroundTask.start(DATA_ID, "save_native", OWNER)
    session = get_session()
    session.add(
        BackgroundTask(
            data_id=DATA_ID,
            kind="save_native",
            owner=OWNER,
            state="pending",
            updated_at=task.updated_at,
        )
    )
    with pytest.raises(IntegrityError):
        session.flush()


@pytest.mark.usefixtures("clean_database")
def test_background_task_delete_of_data() -> None:
    task_id = start_committed(DATA_ID)
    other_id = start_committed(OTHER_DATA_ID)

    BackgroundTask.delete_of_data(DATA_ID)
    BackgroundTask.delete_of_data("unknown")
    get_session().commit()
    assert committed_row(task_id) is None
    assert committed_row(other_id) is not None


def test_background_task_old_api_is_removed() -> None:
    assert not hasattr(BackgroundTask, "get")
    assert not hasattr(BackgroundTask, "all_of")
    assert not hasattr(BackgroundTask, "finish")
    assert not hasattr(BackgroundTask, "fail")


@pytest.mark.usefixtures("clean_database")
def test_background_task_read_committed_by_kind_and_data_ids() -> None:
    assert BackgroundTask.read_committed("save_native", None) == []
    task_id = start_committed(DATA_ID)
    other_id = start_committed(OTHER_DATA_ID)
    BackgroundTask.record_failed(other_id, "error")

    assert _ids(BackgroundTask.read_committed("save_native", None)) == {task_id, other_id}
    assert _ids(BackgroundTask.read_committed("save_native", [DATA_ID])) == {task_id}
    assert _ids(BackgroundTask.read_committed("save_native", {DATA_ID, OTHER_DATA_ID})) == {
        task_id,
        other_id,
    }
    assert BackgroundTask.read_committed("save_native", ["unknown"]) == []
    assert BackgroundTask.read_committed("save_native", []) == []


@pytest.mark.usefixtures("clean_database")
def test_background_task_read_committed_returns_detached_loaded_rows() -> None:
    task_id = start_committed(DATA_ID)
    BackgroundTask.record_failed(task_id, "File not written")

    [row] = BackgroundTask.read_committed("save_native", [DATA_ID])
    assert row not in get_session()
    assert (row.id, row.data_id, row.kind, row.owner, row.state, row.error) == (
        task_id,
        DATA_ID,
        "save_native",
        OWNER,
        "failed",
        "File not written",
    )
    assert row.updated_at > 0


@pytest.mark.usefixtures("clean_database")
def test_background_task_read_committed_ignores_caller_uncommitted_rows() -> None:
    committed_id = start_committed(DATA_ID)
    uncommitted = BackgroundTask.start(OTHER_DATA_ID, "save_native", OWNER)
    BackgroundTask.delete_of_data(DATA_ID)
    session = get_session()

    rows = BackgroundTask.read_committed("save_native", None)
    assert _ids(rows) == {committed_id}
    assert _ids(list(session.scalars(select(BackgroundTask)))) == {uncommitted.id}
    assert all(row not in session for row in rows)
    session.rollback()


@pytest.mark.usefixtures("clean_database")
def test_background_task_read_committed_from_another_thread() -> None:
    task_id = start_committed(DATA_ID)
    rows = in_worker_thread(lambda: BackgroundTask.read_committed("save_native", [DATA_ID]))
    assert [(row.id, row.owner, row.state) for row in rows] == [(task_id, OWNER, "pending")]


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


@pytest.mark.usefixtures("clean_database")
def test_background_task_read_committed_raises_when_database_is_locked(
    short_timeout_sessions: Path,
) -> None:
    task_id = start_committed(DATA_ID)
    lock = sqlite3.connect(short_timeout_sessions, isolation_level=None)
    try:
        lock.execute("BEGIN EXCLUSIVE")
        with pytest.raises(OperationalError, match="database is locked"):
            BackgroundTask.read_committed("save_native", None)
    finally:
        lock.rollback()
        lock.close()
    assert _ids(BackgroundTask.read_committed("save_native", None)) == {task_id}


@pytest.mark.usefixtures("clean_database", "reopen_database")
def test_background_task_read_committed_raises_when_database_is_not_initialized() -> None:
    close_database()
    with pytest.raises(DatabaseNotInitializedError):
        BackgroundTask.read_committed("save_native", None)


@pytest.mark.usefixtures("clean_database")
@pytest.mark.parametrize("run", RUNNERS)
def test_background_task_record_finished_deletes_only_its_row(
    run: Callable[[Callable[[], None]], None],
) -> None:
    superseded_id = start_committed(DATA_ID)
    task_id = start_committed(DATA_ID)
    other_id = start_committed(OTHER_DATA_ID)

    run(lambda: BackgroundTask.record_finished(superseded_id))
    row = committed_row(task_id)
    assert row is not None
    assert row.state == "pending"

    run(lambda: BackgroundTask.record_finished(other_id))
    assert committed_row(other_id) is None
    assert committed_row(task_id) is not None


@pytest.mark.usefixtures("clean_database")
@pytest.mark.parametrize("run", RUNNERS)
def test_background_task_record_failed_sets_state_and_error(
    run: Callable[[Callable[[], None]], None],
) -> None:
    superseded_id = start_committed(DATA_ID)
    task_id = start_committed(DATA_ID)
    set_updated_at(task_id, 0.0)

    run(lambda: BackgroundTask.record_failed(superseded_id, "old error"))
    row = committed_row(task_id)
    assert row is not None
    assert (row.state, row.error, row.updated_at) == ("pending", None, 0.0)

    before = time.time()
    run(lambda: BackgroundTask.record_failed(task_id, "File not written"))
    row = committed_row(task_id)
    assert row is not None
    assert row.state == "failed"
    assert row.error == "File not written"
    assert row.owner == OWNER
    assert before <= row.updated_at <= time.time()


@pytest.mark.usefixtures("clean_database")
@pytest.mark.parametrize("run", RUNNERS)
def test_background_task_finalization_leaves_caller_session(
    run: Callable[[Callable[[], None]], None],
) -> None:
    finished_id = start_committed(DATA_ID)
    failed_id = start_committed(OTHER_DATA_ID)
    session = get_session()
    uncommitted = BackgroundTask(
        data_id="c" * 32, kind="save_native", owner=OWNER, state="pending", updated_at=1.0
    )
    session.add(uncommitted)

    run(lambda: BackgroundTask.record_finished(finished_id))
    run(lambda: BackgroundTask.record_failed(failed_id, "error"))
    assert uncommitted in session.new
    session.rollback()
    assert BackgroundTask.read_committed("save_native", ["c" * 32]) == []
    assert committed_row(finished_id) is None
    failed = committed_row(failed_id)
    assert failed is not None
    assert failed.state == "failed"


@pytest.mark.usefixtures("clean_database")
@pytest.mark.parametrize(
    "finalize",
    [
        pytest.param(BackgroundTask.record_finished, id="record_finished"),
        pytest.param(
            lambda task_id: BackgroundTask.record_failed(task_id, "error"), id="record_failed"
        ),
    ],
)
def test_background_task_finalization_raises_when_database_is_locked(
    short_timeout_sessions: Path, finalize: Callable[[str], None]
) -> None:
    task_id = start_committed(DATA_ID)
    lock = sqlite3.connect(short_timeout_sessions, isolation_level=None)
    try:
        lock.execute("BEGIN IMMEDIATE")
        with pytest.raises(OperationalError, match="database is locked"):
            finalize(task_id)
    finally:
        lock.rollback()
        lock.close()
    row = committed_row(task_id)
    assert row is not None
    assert (row.state, row.error) == ("pending", None)


@pytest.mark.usefixtures("clean_database")
def test_background_task_finalization_of_unknown_task() -> None:
    task_id = start_committed(DATA_ID)
    BackgroundTask.record_finished("unknown")
    BackgroundTask.record_failed("unknown", "error")
    assert _rows(get_session()) == [(task_id, "pending", None)]


@pytest.mark.usefixtures("clean_database", "reopen_database")
def test_background_task_finalization_with_closed_database() -> None:
    task_id = start_committed(DATA_ID)
    db_path = get_session().get_bind().engine.url.database
    assert db_path is not None
    close_database()
    BackgroundTask.record_finished(task_id)
    BackgroundTask.record_failed(task_id, "error")
    init_database(Path(db_path))
    assert [
        (row.id, row.state, row.error)
        for row in BackgroundTask.read_committed("save_native", [DATA_ID])
    ] == [(task_id, "pending", None)]


def _datas_only_database(db_path: Path) -> None:
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.tables["datas"].create(engine)
    engine.dispose()
    assert table_names(db_path) == ["datas"]


@pytest.mark.usefixtures("clean_database", "reopen_database")
def test_init_database_without_tables_on_datas_only_file(tmp_path: Path) -> None:
    db_path = tmp_path / "project.db"
    _datas_only_database(db_path)
    close_database()
    init_database(db_path, create_tables=False)
    get_session().connection()
    assert table_names(db_path) == ["datas"]


@pytest.mark.usefixtures("clean_database", "reopen_database")
def test_init_database_without_tables_on_new_file(tmp_path: Path) -> None:
    db_path = tmp_path / "project.db"
    close_database()
    init_database(db_path, create_tables=False)
    get_session().connection()
    assert table_names(db_path) == []


@pytest.mark.usefixtures("clean_database", "reopen_database")
def test_init_database_with_tables_creates_background_tasks(tmp_path: Path) -> None:
    db_path = tmp_path / "project.db"
    close_database()
    init_database(db_path)
    assert table_names(db_path) == ["background_tasks", "datas"]


@pytest.mark.usefixtures("clean_database", "reopen_database")
def test_background_task_ensure_table_creates_only_background_tasks(tmp_path: Path) -> None:
    db_path = tmp_path / "project.db"
    _datas_only_database(db_path)
    close_database()
    init_database(db_path, create_tables=False)

    BackgroundTask.ensure_table()
    assert table_names(db_path) == ["background_tasks", "datas"]
    task_id = start_committed(DATA_ID)
    BackgroundTask.ensure_table()
    assert table_names(db_path) == ["background_tasks", "datas"]
    assert _ids(BackgroundTask.read_committed("save_native", None)) == {task_id}


@pytest.mark.usefixtures("clean_database", "reopen_database")
def test_background_task_ensure_table_on_new_file(tmp_path: Path) -> None:
    db_path = tmp_path / "project.db"
    close_database()
    init_database(db_path, create_tables=False)
    BackgroundTask.ensure_table()
    assert table_names(db_path) == ["background_tasks"]


@pytest.mark.usefixtures("clean_database", "reopen_database")
def test_background_task_ensure_table_raises_when_database_is_not_initialized() -> None:
    close_database()
    with pytest.raises(DatabaseNotInitializedError):
        BackgroundTask.ensure_table()
