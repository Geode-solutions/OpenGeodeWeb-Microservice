import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, get_args

import pytest
from sqlalchemy import create_engine, inspect, select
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
    close_database,
    get_session,
    init_database,
)
from opengeodeweb_microservice.database.data import Data
from opengeodeweb_microservice.database.data_types import (
    GeodeImageType,
    GeodeMeshType,
    GeodePolygonMeshType,
    GeodePolyhedronMeshType,
    InvalidGeodeObjectTypeError,
    ViewerObjectType,
    _flatten_literal_args,
    geode_object_type,
)

if TYPE_CHECKING:
    from collections.abc import Callable

# The generated files ship with the npm package, not the Python one: read them from the sources
DATABASE_DIR = Path(__file__).parents[1] / "src" / "opengeodeweb_microservice" / "database"
GEODE_ID = "01a08187-2c4c-7e64-85c5-52c3439f0626"


@pytest.mark.usefixtures("clean_database")
def test_data_crud_operations() -> None:
    data = Data.create(
        geode_id=GEODE_ID,
        geode_object_type="BRep",
        viewer_object_type="model",
        viewer_elements_type="test_type",
    )
    assert data.id is not None
    assert isinstance(data.id, str)
    assert len(data.id) == 32

    retrieved = Data.get(data.id)
    assert retrieved is not None
    assert isinstance(retrieved, Data)
    assert retrieved.geode_object_type == "BRep"
    assert retrieved.geode_id == GEODE_ID
    assert retrieved.id == data.id
    non_existent = Data.get("fake_id")
    assert non_existent is None


@pytest.mark.usefixtures("clean_database")
def test_data_with_file_assignments() -> None:
    data = Data.create(
        geode_id=GEODE_ID,
        geode_object_type="BRep",
        viewer_object_type="model",
        viewer_elements_type="test_type",
    )
    data_id = data.id
    data.native_file = "native.og_brep"
    data.viewable_file = "viewable.vtm"
    data.light_viewable_file = "light.vtp"

    with get_session() as session:
        session.add(data)
        session.commit()

    retrieved = Data.get(data_id)
    assert retrieved is not None
    assert retrieved.native_file == "native.og_brep"
    assert retrieved.viewable_file == "viewable.vtm"
    assert retrieved.light_viewable_file == "light.vtp"
    assert retrieved.geode_object_type == "BRep"


@pytest.mark.usefixtures("clean_database")
def test_data_geode_id_is_not_unique() -> None:
    first = Data.create(
        geode_id=GEODE_ID,
        geode_object_type="BRep",
        viewer_object_type="model",
        viewer_elements_type="test_type",
    )
    second = Data.create(
        geode_id=GEODE_ID,
        geode_object_type="BRep",
        viewer_object_type="model",
        viewer_elements_type="test_type",
    )
    assert first.id != second.id
    session = get_session()
    rows = session.scalars(select(Data).where(Data.geode_id == GEODE_ID)).all()
    assert {row.id for row in rows} == {first.id, second.id}


@pytest.mark.usefixtures("clean_database")
@pytest.mark.parametrize("image_type", ["RasterImage2D", "RasterImage3D"])
def test_data_image_viewer_object_type(image_type: GeodeImageType) -> None:
    data = Data.create(
        geode_id=GEODE_ID,
        geode_object_type=image_type,
        viewer_object_type="image",
        viewer_elements_type="default",
    )
    retrieved = Data.get(data.id)
    assert retrieved is not None
    assert retrieved.viewer_object_type == "image"
    assert retrieved.geode_object_type == image_type


@pytest.mark.parametrize("image_type", ["RasterImage2D", "RasterImage3D"])
def test_image_types_are_geode_object_types(image_type: str) -> None:
    assert geode_object_type(image_type) == image_type
    assert image_type in get_args(GeodeImageType)
    assert image_type not in get_args(GeodePolygonMeshType)
    assert image_type not in get_args(GeodePolyhedronMeshType)
    assert image_type not in _flatten_literal_args(GeodeMeshType)


def test_invalid_geode_object_type() -> None:
    with pytest.raises(InvalidGeodeObjectTypeError):
        geode_object_type("RasterImage4D")


def test_viewer_object_types_start_with_image() -> None:
    assert get_args(ViewerObjectType) == ("image", "mesh", "model")


def test_generated_data_types_have_image() -> None:
    values = json.loads((DATABASE_DIR / "data_types.json").read_text())
    assert values["GeodeImageType"] == ["RasterImage2D", "RasterImage3D"]
    assert values["ViewerObjectType"] == ["image", "mesh", "model"]
    assert values["GeodeObjectType"][:2] == ["RasterImage2D", "RasterImage3D"]
    assert "RasterImage2D" not in values["GeodePolygonMeshType"]
    assert "RasterImage3D" not in values["GeodePolyhedronMeshType"]
    declarations = (DATABASE_DIR / "data_types.d.ts").read_text()
    assert 'export type GeodeImageType = "RasterImage2D" | "RasterImage3D";' in declarations
    assert (
        "export type GeodeObjectType = GeodeImageType | GeodeMeshType | GeodeModelType;"
        in declarations
    )
    assert 'export type ViewerObjectType = "image" | "mesh" | "model";' in declarations


DATA_ID = "a" * 32
OTHER_DATA_ID = "b" * 32


def _start_committed(data_id: str) -> str:
    task_id = BackgroundTask.start(data_id, "save_native").id
    get_session().commit()
    return task_id


def _committed_row(task_id: str) -> BackgroundTask | None:
    session = get_session()
    session.expire_all()
    return session.get(BackgroundTask, task_id)


def _set_updated_at(task_id: str, updated_at: float) -> None:
    session = get_session()
    row = session.get(BackgroundTask, task_id)
    assert row is not None
    row.updated_at = updated_at
    session.commit()


def _table_names(db_path: Path) -> list[str]:
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        return sorted(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def _in_calling_thread(function: Callable[[], None]) -> None:
    function()


def _in_worker_thread(function: Callable[[], None]) -> None:
    with ThreadPoolExecutor(max_workers=1) as executor:
        executor.submit(function).result()


RUNNERS = [
    pytest.param(_in_calling_thread, id="calling_thread"),
    pytest.param(_in_worker_thread, id="worker_thread"),
]


def test_background_task_types() -> None:
    assert get_args(BackgroundTaskKind) == ("save_native",)
    assert get_args(BackgroundTaskState) == ("pending", "failed")


@pytest.mark.usefixtures("clean_database")
def test_background_task_start_creates_pending_row() -> None:
    before = time.time()
    task = BackgroundTask.start(DATA_ID, "save_native")
    assert len(task.id) == 32
    assert int(task.id, 16) >= 0
    assert task.data_id == DATA_ID
    assert task.kind == "save_native"
    assert task.state == "pending"
    assert task.error is None
    assert before <= task.updated_at <= time.time()
    assert BackgroundTask.get(DATA_ID, "save_native") is task


@pytest.mark.usefixtures("clean_database")
def test_background_task_start_again_replaces_row() -> None:
    first = BackgroundTask.start(DATA_ID, "save_native")
    first_id = first.id
    second = BackgroundTask.start(DATA_ID, "save_native")
    assert second.id != first_id

    failed_id = _start_committed(DATA_ID)
    BackgroundTask.fail(failed_id, "error")
    third = BackgroundTask.start(DATA_ID, "save_native")
    get_session().commit()
    assert third.id not in {first_id, second.id, failed_id}
    rows = get_session().scalars(select(BackgroundTask)).all()
    assert [(row.id, row.state, row.error) for row in rows] == [(third.id, "pending", None)]


@pytest.mark.usefixtures("clean_database")
def test_background_task_is_unique_per_data_and_kind() -> None:
    task = BackgroundTask.start(DATA_ID, "save_native")
    session = get_session()
    session.add(
        BackgroundTask(
            data_id=DATA_ID, kind="save_native", state="pending", updated_at=task.updated_at
        )
    )
    with pytest.raises(IntegrityError):
        session.flush()


@pytest.mark.usefixtures("clean_database")
def test_background_task_get_all_of_delete_of_data() -> None:
    assert BackgroundTask.all_of("save_native") == []
    task = BackgroundTask.start(DATA_ID, "save_native")
    other = BackgroundTask.start(OTHER_DATA_ID, "save_native")
    assert BackgroundTask.get(DATA_ID, "save_native") is task
    assert BackgroundTask.get(OTHER_DATA_ID, "save_native") is other
    assert BackgroundTask.get("unknown", "save_native") is None
    assert {row.id for row in BackgroundTask.all_of("save_native")} == {task.id, other.id}

    BackgroundTask.delete_of_data(DATA_ID)
    assert BackgroundTask.get(DATA_ID, "save_native") is None
    assert [row.id for row in BackgroundTask.all_of("save_native")] == [other.id]
    BackgroundTask.delete_of_data("unknown")
    assert [row.id for row in BackgroundTask.all_of("save_native")] == [other.id]


@pytest.mark.usefixtures("clean_database")
@pytest.mark.parametrize("run", RUNNERS)
def test_background_task_finish_deletes_only_its_row(
    run: Callable[[Callable[[], None]], None],
) -> None:
    superseded_id = _start_committed(DATA_ID)
    task_id = _start_committed(DATA_ID)
    other_id = _start_committed(OTHER_DATA_ID)

    run(lambda: BackgroundTask.finish(superseded_id))
    row = _committed_row(task_id)
    assert row is not None
    assert row.state == "pending"

    run(lambda: BackgroundTask.finish(other_id))
    assert _committed_row(other_id) is None
    assert _committed_row(task_id) is not None


@pytest.mark.usefixtures("clean_database")
@pytest.mark.parametrize("run", RUNNERS)
def test_background_task_fail_sets_state_and_error(
    run: Callable[[Callable[[], None]], None],
) -> None:
    superseded_id = _start_committed(DATA_ID)
    task_id = _start_committed(DATA_ID)
    _set_updated_at(task_id, 0.0)

    run(lambda: BackgroundTask.fail(superseded_id, "old error"))
    row = _committed_row(task_id)
    assert row is not None
    assert (row.state, row.error, row.updated_at) == ("pending", None, 0.0)

    before = time.time()
    run(lambda: BackgroundTask.fail(task_id, "File not written"))
    row = _committed_row(task_id)
    assert row is not None
    assert row.state == "failed"
    assert row.error == "File not written"
    assert before <= row.updated_at <= time.time()


@pytest.mark.usefixtures("clean_database")
@pytest.mark.parametrize("run", RUNNERS)
def test_background_task_finalization_leaves_caller_session(
    run: Callable[[Callable[[], None]], None],
) -> None:
    finished_id = _start_committed(DATA_ID)
    failed_id = _start_committed(OTHER_DATA_ID)
    session = get_session()
    uncommitted = BackgroundTask(
        data_id="c" * 32, kind="save_native", state="pending", updated_at=1.0
    )
    session.add(uncommitted)

    run(lambda: BackgroundTask.finish(finished_id))
    run(lambda: BackgroundTask.fail(failed_id, "error"))
    assert uncommitted in session.new
    session.rollback()
    assert BackgroundTask.get("c" * 32, "save_native") is None
    assert _committed_row(finished_id) is None
    failed = _committed_row(failed_id)
    assert failed is not None
    assert failed.state == "failed"


@pytest.mark.usefixtures("clean_database")
@pytest.mark.parametrize(
    "finalize",
    [
        pytest.param(BackgroundTask.finish, id="finish"),
        pytest.param(lambda task_id: BackgroundTask.fail(task_id, "error"), id="fail"),
    ],
)
def test_background_task_finalization_raises_when_database_is_locked(
    monkeypatch: pytest.MonkeyPatch, finalize: Callable[[str], None]
) -> None:
    task_id = _start_committed(DATA_ID)
    db_path = get_session().get_bind().engine.url.database
    assert db_path is not None
    # Short busy timeout: fail fast instead of waiting the default 5 s
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"timeout": 0.1})
    monkeypatch.setattr(background_task, "new_session", lambda: Session(engine))
    lock = sqlite3.connect(db_path, isolation_level=None)
    try:
        lock.execute("BEGIN IMMEDIATE")
        with pytest.raises(OperationalError, match="database is locked"):
            finalize(task_id)
    finally:
        lock.rollback()
        lock.close()
        engine.dispose()
    row = _committed_row(task_id)
    assert row is not None
    assert (row.state, row.error) == ("pending", None)


@pytest.mark.usefixtures("clean_database")
def test_background_task_finalization_of_unknown_task() -> None:
    task_id = _start_committed(DATA_ID)
    BackgroundTask.finish("unknown")
    BackgroundTask.fail("unknown", "error")
    rows = get_session().scalars(select(BackgroundTask)).all()
    assert [(row.id, row.state, row.error) for row in rows] == [(task_id, "pending", None)]


@pytest.mark.usefixtures("clean_database", "reopen_database")
def test_background_task_finalization_with_closed_database() -> None:
    task_id = _start_committed(DATA_ID)
    db_path = get_session().get_bind().engine.url.database
    assert db_path is not None
    close_database()
    BackgroundTask.finish(task_id)
    BackgroundTask.fail(task_id, "error")
    init_database(Path(db_path))
    row = BackgroundTask.get(DATA_ID, "save_native")
    assert row is not None
    assert (row.id, row.state, row.error) == (task_id, "pending", None)


@pytest.mark.usefixtures("clean_database", "reopen_database")
def test_init_database_without_tables_creates_background_tasks(tmp_path: Path) -> None:
    db_path = tmp_path / "project.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.tables["datas"].create(engine)
    engine.dispose()
    assert _table_names(db_path) == ["datas"]

    close_database()
    init_database(db_path, create_tables=False)
    assert _table_names(db_path) == ["background_tasks", "datas"]
    task_id = _start_committed(DATA_ID)
    task = BackgroundTask.get(DATA_ID, "save_native")
    assert task is not None
    assert task.id == task_id


@pytest.mark.usefixtures("clean_database", "reopen_database")
def test_init_database_without_tables_on_new_file(tmp_path: Path) -> None:
    db_path = tmp_path / "project.db"
    close_database()
    init_database(db_path, create_tables=False)
    assert _table_names(db_path) == ["background_tasks"]
