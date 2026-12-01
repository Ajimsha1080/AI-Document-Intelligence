from typing import AsyncGenerator
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session, declarative_base
from sqlalchemy.pool import NullPool
from app.core.config import settings

# Engine setup
engine = create_async_engine(
    settings.DATABASE_URL,
    # Survives a database restart
    pool_pre_ping=True,
    echo=False,
    future=True,
    # SQLite requires check_same_thread=False
    connect_args={"check_same_thread": False} if "sqlite" in settings.DATABASE_URL else {}
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False
)

def create_worker_engine():
    """Creates a dedicated worker engine with NullPool to prevent event loop binding conflicts across jobs."""
    return create_async_engine(
        settings.DATABASE_URL,
        echo=False,
        future=True,
        poolclass=NullPool,
        connect_args={"check_same_thread": False} if "sqlite" in settings.DATABASE_URL else {}
    )

def create_worker_sessionmaker(worker_engine=None):
    eng = worker_engine or create_worker_engine()
    return async_sessionmaker(
        bind=eng,
        class_=AsyncSession,
        expire_on_commit=False,
        autocommit=False,
        autoflush=False
    )

Base = declarative_base()

def _enter_tenant(connection, tenant_id: str) -> None:
    connection.exec_driver_sql("SET LOCAL ROLE docintel_app")
    connection.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tenant_id})


@event.listens_for(Session, "after_begin")
def _on_begin(session, transaction, connection) -> None:
    # Both settings end with the transaction, so a pooled connection never keeps them
    tenant_id = session.info.get("tenant_id")
    if tenant_id and connection.dialect.name == "postgresql":
        _enter_tenant(connection, tenant_id)


async def bind_tenant(db: AsyncSession, tenant_id: str) -> None:
    """
    From here on PostgreSQL itself hides other tenants' rows from this session (row-level security),
    in case a query ever forgets its tenant filter. No effect on SQLite.
    """
    db.info["tenant_id"] = tenant_id
    if db.get_bind().dialect.name == "postgresql" and db.in_transaction():
        connection = await db.connection()
        await connection.run_sync(_enter_tenant, tenant_id)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()
