import asyncio
import os
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
import pytest_asyncio
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import inspect, pool, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from adaptive_ui_service.app.core.database import create_sessionmaker
from adaptive_ui_service.app.db.models import AuditLog, Base, Diff, Version

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL, reason="TEST_DATABASE_URL is not set"
)

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"
TABLES = {"versions", "diffs", "audit_log"}


def alembic_config() -> Config:
    config = Config(ALEMBIC_INI)
    config.attributes["database_url"] = TEST_DATABASE_URL
    config.attributes["configure_logger"] = False
    return config


async def fetch_table_names() -> set[str]:
    engine = create_async_engine(TEST_DATABASE_URL, poolclass=pool.NullPool)
    async with engine.connect() as connection:
        names = await connection.run_sync(
            lambda sync_conn: set(inspect(sync_conn).get_table_names())
        )
    await engine.dispose()
    return names


def table_names() -> set[str]:
    return asyncio.run(fetch_table_names())


@pytest.fixture(scope="module")
def migrated_database() -> Iterator[None]:
    config = alembic_config()
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    yield
    command.downgrade(config, "base")


@pytest_asyncio.fixture
async def session(migrated_database: None) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(TEST_DATABASE_URL, poolclass=pool.NullPool)
    async with engine.begin() as connection:
        await connection.execute(
            text("TRUNCATE audit_log, diffs, versions RESTART IDENTITY")
        )
    async with create_sessionmaker(engine)() as db_session:
        yield db_session
    await engine.dispose()


async def add_version(session: AsyncSession, **values) -> Version:
    version = Version(**values)
    session.add(version)
    await session.flush()
    return version


def test_upgrade_creates_diff_store_tables(migrated_database: None) -> None:
    assert TABLES <= table_names()


@pytest.mark.asyncio
async def test_models_match_migrations(migrated_database: None) -> None:
    engine = create_async_engine(TEST_DATABASE_URL, poolclass=pool.NullPool)
    async with engine.connect() as connection:
        differences = await connection.run_sync(
            lambda sync_conn: compare_metadata(
                MigrationContext.configure(sync_conn), Base.metadata
            )
        )
    await engine.dispose()

    assert differences == []


def test_migrations_can_be_reapplied(migrated_database: None) -> None:
    config = alembic_config()

    command.downgrade(config, "base")
    assert not TABLES & table_names()

    command.upgrade(config, "head")
    command.upgrade(config, "head")
    assert TABLES <= table_names()


@pytest.mark.asyncio
async def test_second_active_version_in_same_scope_is_rejected(
    session: AsyncSession,
) -> None:
    await add_version(session, user_id=1, project_id=10, is_active=True)

    with pytest.raises(IntegrityError, match="uq_versions_one_active_per_scope"):
        await add_version(session, user_id=1, project_id=10, is_active=True)


@pytest.mark.asyncio
async def test_active_versions_are_scoped_per_user_and_project(
    session: AsyncSession,
) -> None:
    await add_version(session, user_id=1, project_id=10, is_active=True)
    await add_version(session, user_id=1, project_id=11, is_active=True)
    await add_version(session, user_id=2, project_id=10, is_active=True)
    await add_version(session, user_id=1, project_id=10, is_active=False)
    await session.commit()

    active = await session.scalars(select(Version).where(Version.is_active))
    assert len(active.all()) == 3


@pytest.mark.asyncio
async def test_active_version_can_be_switched_in_one_transaction(
    session: AsyncSession,
) -> None:
    first = await add_version(session, user_id=1, project_id=10, is_active=True)
    second = await add_version(
        session, user_id=1, project_id=10, parent_id=first.version_id
    )
    await session.commit()

    await session.execute(
        update(Version)
        .where(Version.user_id == 1, Version.project_id == 10, Version.is_active)
        .values(is_active=False)
    )
    await session.execute(
        update(Version)
        .where(Version.version_id == second.version_id)
        .values(is_active=True)
    )
    await session.commit()

    active = await session.scalar(
        select(Version.version_id).where(
            Version.user_id == 1, Version.project_id == 10, Version.is_active
        )
    )
    assert active == second.version_id


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("user_id", "project_id"), [(2, 10), (1, 11)], ids=["other-user", "other-project"]
)
async def test_parent_must_share_user_and_project(
    session: AsyncSession, user_id: int, project_id: int
) -> None:
    parent = await add_version(session, user_id=1, project_id=10)

    with pytest.raises(IntegrityError, match="fk_versions_parent_same_scope"):
        await add_version(
            session,
            user_id=user_id,
            project_id=project_id,
            parent_id=parent.version_id,
        )


@pytest.mark.asyncio
async def test_version_cannot_be_its_own_parent(session: AsyncSession) -> None:
    version = await add_version(session, user_id=1, project_id=10)

    with pytest.raises(IntegrityError, match="ck_versions_not_own_parent"):
        await session.execute(
            update(Version)
            .where(Version.version_id == version.version_id)
            .values(parent_id=version.version_id)
        )


@pytest.mark.asyncio
async def test_diff_payload_round_trips_as_jsonb(session: AsyncSession) -> None:
    version = await add_version(session, user_id=1, project_id=10)
    payload = {"action": "set_column_visibility", "target": "assignedTo"}
    session.add(Diff(version_id=version.version_id, payload=payload))
    await session.commit()

    stored = await session.scalar(
        select(Diff.payload).where(Diff.payload["target"].astext == "assignedTo")
    )
    assert stored == payload


@pytest.mark.asyncio
async def test_diff_payload_must_be_an_object(session: AsyncSession) -> None:
    version = await add_version(session, user_id=1, project_id=10)
    session.add(Diff(version_id=version.version_id, payload=["not", "an", "object"]))

    with pytest.raises(IntegrityError, match="ck_diffs_payload_is_object"):
        await session.flush()


@pytest.mark.asyncio
async def test_version_with_diffs_cannot_be_deleted(session: AsyncSession) -> None:
    version = await add_version(session, user_id=1, project_id=10)
    session.add(Diff(version_id=version.version_id, payload={}))
    await session.flush()

    with pytest.raises(IntegrityError, match="diffs_version_id_fkey"):
        await session.execute(
            text("DELETE FROM versions WHERE version_id = :id"),
            {"id": version.version_id},
        )


@pytest.mark.asyncio
async def test_audit_log_entry_without_version_is_timestamped(
    session: AsyncSession,
) -> None:
    session.add(AuditLog(user_id=1, project_id=10, action="reject"))
    await session.commit()

    entry = await session.scalar(select(AuditLog))
    assert entry.version_id is None
    assert entry.timestamp is not None


@pytest.mark.asyncio
async def test_audit_log_rejects_unknown_version(session: AsyncSession) -> None:
    session.add(
        AuditLog(user_id=1, project_id=10, action="apply", version_id=uuid.uuid4())
    )

    with pytest.raises(IntegrityError, match="audit_log_version_id_fkey"):
        await session.flush()
