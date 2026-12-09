"""Background tasks of a data shared by the processes using the database

A row exists only while its task is pending or failed: no row means done.
"""

import time
import uuid
from typing import TYPE_CHECKING, Literal, cast

from sqlalchemy import Float, String, UniqueConstraint, delete, select, update
from sqlalchemy.orm import Mapped, mapped_column

from opengeodeweb_microservice.schema_types import DataId  # noqa: TC001

from .base import Base
from .connection import DatabaseNotInitializedError, get_engine, get_session, new_session

if TYPE_CHECKING:
    from collections.abc import Collection

    from sqlalchemy import Table
    from sqlalchemy.sql import Executable

BackgroundTaskKind = Literal["save_native", "save_light_viewable"]
BackgroundTaskState = Literal["pending", "failed"]


class BackgroundTask(Base):
    """start and delete_of_data use the caller's session, committed by the caller.
    record_finished, record_failed and read_committed use a short session of their own."""

    __tablename__ = "background_tasks"
    __table_args__ = (UniqueConstraint("data_id", "kind"),)

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: uuid.uuid4().hex)
    data_id: Mapped[DataId] = mapped_column(String, nullable=False, index=True)
    kind: Mapped[BackgroundTaskKind] = mapped_column(String, nullable=False)
    # Id of the process that started the task
    owner: Mapped[str] = mapped_column(String, nullable=False)
    state: Mapped[BackgroundTaskState] = mapped_column(String, nullable=False)
    error: Mapped[str | None] = mapped_column(String, nullable=True)
    # Diagnostic only, in epoch seconds: when the task started or last failed
    updated_at: Mapped[float] = mapped_column(Float, nullable=False)

    @staticmethod
    def ensure_table() -> None:
        """Create the table if missing; raises DatabaseNotInitializedError"""
        cast("Table", BackgroundTask.__table__).create(get_engine(), checkfirst=True)

    @staticmethod
    def start(data_id: DataId, kind: BackgroundTaskKind, owner: str) -> BackgroundTask:
        """Add a pending task, replacing any previous task of this data and kind"""
        session = get_session()
        session.execute(
            delete(BackgroundTask).where(
                BackgroundTask.data_id == data_id, BackgroundTask.kind == kind
            )
        )
        task = BackgroundTask(
            data_id=data_id, kind=kind, owner=owner, state="pending", updated_at=time.time()
        )
        session.add(task)
        session.flush()
        return task

    @staticmethod
    def read_committed(
        kind: BackgroundTaskKind, data_ids: Collection[str] | None
    ) -> list[BackgroundTask]:
        """Committed tasks of this kind, of these data unless None, detached and loaded

        Raises DatabaseNotInitializedError; OperationalError when the database is locked.
        """
        query = select(BackgroundTask).where(BackgroundTask.kind == kind)
        if data_ids is not None:
            query = query.where(BackgroundTask.data_id.in_(data_ids))
        with new_session() as session:
            return list(session.scalars(query))

    @staticmethod
    def delete_of_data(data_id: DataId) -> None:
        session = get_session()
        session.execute(delete(BackgroundTask).where(BackgroundTask.data_id == data_id))

    @staticmethod
    def record_finished(task_id: str) -> None:
        """Delete the task, committed at once in a session of its own"""
        _execute_committed(delete(BackgroundTask).where(BackgroundTask.id == task_id))

    @staticmethod
    def record_failed(task_id: str, error: str) -> None:
        """Mark the task failed, committed at once in a session of its own"""
        _execute_committed(
            update(BackgroundTask)
            .where(BackgroundTask.id == task_id)
            .values(state="failed", error=error, updated_at=time.time())
        )


def _execute_committed(statement: Executable) -> None:
    """Run the statement in a new session, committed at once; no-op when the database is closed"""
    try:
        session = new_session()
    except DatabaseNotInitializedError:
        return
    with session, session.begin():
        session.execute(statement)
