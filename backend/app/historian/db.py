"""Database Session and Connection Health Management.

The module owns the connection engine of the platform's historian and the
readiness evaluation of that store.

The readiness evaluation is a sequence of gates, each one stronger than the
last, so that the operator can tell a *configuration* problem from an
*outage*, an *unmigrated* database from an unreachable one, and a database
that is *behind the release* from one that is complete:

1. ``configured`` — the application resolves a database URL, so a deployment
   can reach a database in principle.
2. ``reachable`` — a connection through that URL was established.
3. ``schema_missing`` — every table the ORM models declare exists.
4. ``revision_unknown`` / ``revision_mismatch`` — the database records the
   migration revision the release expects, or names the one it is behind.
5. ``complete`` — the database is reachable and carries the migration
   revision of the release.

The revision gate exists because the table list cannot see a migration that
adds a *column* rather than a table: such a database holds every table the
models declare and is still behind the release.

**A migration is never part of this module.** Running a migration from inside
the application would execute one per worker instance, and a deployment that
was upgraded without its database being migrated is another failure mode the
database has to report: the readiness probe answers it. The migration of a
database is an explicit, deliberate operator action, executed by the
``migrate`` service of the deployment, documented by ``docs/``.

The expected revision is read from the **migration scripts** on disk, which
is a file read with no database connection and no migration run. The probe
reads the revision the database records; it never writes one.

The unittests drive the service with their own engine, so the module never
assumes a specific server is reachable.

Every connection attempt is bounded by a timeout, so the probe answers with
the reason for a failure rather than hanging the process forever.
"""

import logging
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.app.core.config import settings
from backend.app.historian.models import Base

logger = logging.getLogger(__name__)

#: Maximum time, in seconds, a connection attempt is allowed to take. A
#: database that never answers the handshake holds the readiness probe and the
#: operator no information about why.
CONNECT_TIMEOUT_S: float = 5.0

#: The Alembic configuration of the release. The path is resolved against
#: the installed package, so the probe finds the migration scripts whatever
#: the working directory of the process is.
ALEMBIC_INI_PATH: Path = Path(__file__).resolve().parents[2] / "alembic.ini"


engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,
    future=True,
    pool_pre_ping=True,
    connect_args={"timeout": int(CONNECT_TIMEOUT_S)},
)

AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Dependency for obtaining async database sessions."""
    async with AsyncSessionLocal() as session:
        yield session


async def check_database_health() -> dict[str, Any]:
    """Perform database connection ping and return health status dictionary."""
    try:
        async with AsyncSessionLocal() as session:
            result = await session.execute(text("SELECT 1"))
            val = result.scalar()
            if val == 1:
                return {
                    "database": "postgresql",
                    "status": "HEALTHY",
                    "connected": True,
                }
            return {"database": "postgresql", "status": "UNHEALTHY", "connected": False}
    except Exception as e:
        logger.warning("Database health check ping failed: %s", e)
        return {
            "database": "postgresql",
            "status": "UNAVAILABLE",
            "connected": False,
            "error": str(e),
        }


def get_expected_tables() -> frozenset[str]:
    """Return the table names the application requires from the database.

    The names come from the ORM metadata: every table the models declare must
    be created by the migrations of this release. ``alembic_version`` is
    included because a database that never ran a migration has neither the
    tables nor the version table the migration history records.

    A migration that was never run therefore leaves the database incomplete,
    and the readiness evaluation names the missing tables rather than the
    symbols of a table that the application might have wanted.
    """
    tables = set(Base.metadata.tables)
    tables.add("alembic_version")
    return frozenset(tables)


def get_expected_revision() -> str | None:
    """Return the migration revision this release expects.

    The head is read from the **migration scripts on disk**: a file read that
    opens no database connection and runs no migration. The result is
    ``None`` when the scripts cannot be read or when the graph does not have
    exactly one head, and the readiness evaluation reports that rather than
    hiding it behind a "complete" answer.

    Returns:
        The revision the release expects, or ``None`` when it cannot be read.
    """
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    if not ALEMBIC_INI_PATH.is_file():
        logger.error("The Alembic configuration '%s' does not exist.", ALEMBIC_INI_PATH)
        return None
    try:
        script = ScriptDirectory.from_config(Config(str(ALEMBIC_INI_PATH)))
        heads = tuple(script.get_heads())
    except Exception as err:  # noqa: BLE001 - the failure names the cause
        logger.error("The migration graph could not be read: %s", err)
        return None
    if len(heads) != 1:
        logger.error(
            "The migration graph has %d head revisions (%s); a release expects exactly one.",
            len(heads),
            ", ".join(sorted(heads)) or "none",
        )
        return None
    return heads[0]


class DatabaseReadiness:
    """Detailed outcome of the database readiness evaluation."""

    STATUS_CONFIGURED = "configured"
    STATUS_UNCONFIGURED = "unconfigured"
    STATUS_UNREACHABLE = "unreachable"
    STATUS_SCHEMA_MISSING = "schema_missing"
    STATUS_REVISION_UNKNOWN = "revision_unknown"
    STATUS_REVISION_MISMATCH = "revision_mismatch"
    STATUS_COMPLETE = "complete"

    def __init__(
        self,
        *,
        configured: bool = False,
        reachable: bool = False,
        missing_tables: list[str] | None = None,
        current_revisions: list[str] | None = None,
        expected_revision: str | None = None,
        error: str | None = None,
    ) -> None:
        self.configured = configured
        self.reachable = reachable
        self.missing_tables = missing_tables or []
        self.current_revisions = list(current_revisions or [])
        self.expected_revision = expected_revision
        self.error = error

    @property
    def current_revision(self) -> str | None:
        """Return the revision the database records, when it records exactly one.

        The table can hold more than one row only when the migration graph
        has several heads, which the release policy forbids. The whole list
        stays available so that such a database is still described exactly.
        """
        if len(self.current_revisions) == 1:
            return self.current_revisions[0]
        return None

    @property
    def status(self) -> str:
        """Return the readiness state of the database for the response body."""
        if not self.configured:
            return DatabaseReadiness.STATUS_UNCONFIGURED
        if not self.reachable:
            return DatabaseReadiness.STATUS_UNREACHABLE
        if self.missing_tables:
            return DatabaseReadiness.STATUS_SCHEMA_MISSING
        if not self.current_revisions:
            return DatabaseReadiness.STATUS_REVISION_UNKNOWN
        if self.expected_revision is None or self.current_revisions != [self.expected_revision]:
            return DatabaseReadiness.STATUS_REVISION_MISMATCH
        return DatabaseReadiness.STATUS_COMPLETE

    @property
    def complete(self) -> bool:
        """Return whether the database carries the schema *and* the revision of the release."""
        return self.status == DatabaseReadiness.STATUS_COMPLETE

    @property
    def ready(self) -> bool:
        """Return whether every readiness gate passed."""
        return self.complete

    @property
    def reason(self) -> str | None:
        """Return the stable identifier of the readiness failure, if any.

        A database that passed every gate carries no failure, and the value
        must stay empty so that a consumer never reads a failure reason where
        there is only completeness.
        """
        if self.status == DatabaseReadiness.STATUS_COMPLETE:
            return None
        if not self.configured:
            return "DATABASE_UNCONFIGURED"
        if not self.reachable:
            return "DATABASE_UNREACHABLE"
        if self.missing_tables:
            return "DATABASE_SCHEMA_MISSING"
        if not self.current_revisions:
            return "DATABASE_MIGRATION_UNKNOWN"
        return "DATABASE_MIGRATION_MISMATCH"

    def as_state(self) -> dict[str, Any]:
        """Export the evaluation for the health probe response."""
        state: dict[str, Any] = {
            "configured": self.configured,
            "reachable": self.reachable,
            "complete": self.complete,
            "tables": sorted(get_expected_tables()),
        }
        if self.missing_tables:
            state["missing_tables"] = sorted(self.missing_tables)
        if self.current_revision:
            state["current_revision"] = self.current_revision
        if self.current_revisions:
            state["current_revisions"] = list(self.current_revisions)
        if self.expected_revision:
            state["expected_revision"] = self.expected_revision
        if self.error:
            state["error"] = self.error
        return state


async def check_database_readiness() -> DatabaseReadiness:
    """Evaluate the readiness of the database-backed historian store.

    The gates run in order of cost: a connection that cannot be established
    does not waste a query against a table list it cannot read, and a
    completely empty database names every table it wants instead of an
    engine-level error the operator cannot use. The revision is read only
    once every table exists, because a database that is missing a table has
    no version table to read from either.

    The evaluation never writes: it reads the revision the database records
    and compares it with the head of the migration scripts. Applying a
    migration stays an explicit operator action.

    Returns:
        The outcome of the evaluation, with every gate that failed named in
        ``missing_tables``, ``current_revisions`` and ``error`` rather than a
        generic failure.
    """
    configured = bool(settings.DATABASE_URL)
    if not configured:
        return DatabaseReadiness(
            configured=False,
            reachable=False,
            error="no database URL resolved",
        )

    expected_revision = get_expected_revision()

    try:
        async with AsyncSessionLocal() as session:
            await session.execute(text("SELECT 1"))

            result = await session.execute(
                text(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
                )
            )
            tables = {str(name) for name in result.scalars().all()}
            missing_tables = sorted(get_expected_tables() - tables)

            current_revisions: list[str] = []
            if not missing_tables:
                revisions = await session.execute(text("SELECT version_num FROM alembic_version"))
                current_revisions = sorted(str(revision) for revision in revisions.scalars().all())
    except Exception as err:  # noqa: BLE001 - the failure names the cause
        logger.warning("The database readiness check failed: %s", err)
        return DatabaseReadiness(
            configured=True,
            reachable=False,
            expected_revision=expected_revision,
            error=str(err),
        )

    error = None
    if expected_revision is None:
        error = "the migration scripts could not be read, so no revision can be expected"

    return DatabaseReadiness(
        configured=True,
        reachable=True,
        missing_tables=missing_tables,
        current_revisions=current_revisions,
        expected_revision=expected_revision,
        error=error,
    )
