"""Readiness of the historian database store and the migration that serves it.

The readiness probe answers three different questions, each stronger than the
last, and this module tests them against real state:

1. ``unconfigured`` — the application resolved no database URL at all.
2. ``unreachable`` — the application resolved a URL, but it cannot reach the
   database through it.
3. ``schema_missing`` — the database is reachable, but the migrations of the
   release have not been applied to it.

The engine and the session factory of the historian are replaced per test, so
a test of an unmigrated store never witnesses the schema of a migrated one and
every module-level import stays honest. The migration itself is executed by the
``alembic`` tool inside the test process, the same thing the deployment's
``migrate`` service does.
"""

import time
from typing import Any
from unittest import mock

import pytest
from fastapi.testclient import TestClient

from backend.app.historian import db as historian_db
from backend.app.historian.service import HistorianService
from tests.postgres_container import (
    ALEMBIC_COMMAND,
    CONTAINER_PASSWORD,
    CONTAINER_URL_TEMPLATE,
    alembic_env,
    count_rows,
    docker_available,
    engine_for,
    free_port,
    list_tables,
    run_command_with_retries,
    start_container,
    stop_container,
)

#: The migration revision this release expects. The literal is written out on
#: purpose: a new migration that is added without updating the release leaves
#: this constant behind, and the test below fails instead of letting the
#: readiness probe silently expect the wrong revision.
EXPECTED_HEAD_REVISION = "003_revoked_tokens"

#: The revision that holds every table but is not the head of the chain.
INTERMEDIATE_REVISION = "002_user_accounts"


def _fake_table_result(tables) -> Any:
    """Return a result object that yields ``tables`` when the session executes."""

    class FakeResult:
        def scalars(self):
            return self

        def all(self):
            return tables

    return FakeResult()


def _fake_session_faculties(tables=(), error=None, revisions=()):
    """Build the session class that boards the readiness probe against ``tables``.

    The probe opens a session through `AsyncSessionLocal`, so the patched
    object must behave like the factory the probe already knows: it is called
    once and yields one session.

    The probe asks two different questions of the session — which tables the
    database holds, and which migration revision it records — so the fake
    answers each of them with the state it was given.
    """

    class FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def execute(self, statement):
            if error is not None:
                raise error
            query = str(statement)
            if "FROM alembic_version" in query:
                return _fake_table_result(revisions)
            return _fake_table_result(tables)

    return FakeSession()


def _patch_historian_url(tables=(), error=None, revisions=()) -> mock.patch:
    """Return a context manager that boards the readiness probe against ``tables``."""
    return mock.patch.object(
        historian_db,
        "AsyncSessionLocal",
        mock.MagicMock(return_value=_fake_session_faculties(tables, error, revisions)),
    )


@pytest.fixture
def port() -> int:
    """A local port the test can bind to without colliding with anything."""
    return free_port()


# --------------------------------------------------------------------------
# Unit tests of the gated evaluation
# --------------------------------------------------------------------------


def test_expected_tables_holds_every_model_and_the_migration_version() -> None:
    """The comparison must cover every table the ORM declares and the version."""
    tables = historian_db.get_expected_tables()
    assert tables == {
        "alembic_version",
        "alarms_and_events",
        "battery_warranty_metrics",
        "command_records",
        "equipment_inventory",
        "plant_configurations",
        "revoked_tokens",
        "simulation_runs",
        "telemetry_data",
        "users",
    }


@pytest.mark.asyncio
async def test_readiness_unconfigured_when_no_url_resolves() -> None:
    """The probe reports an unrouted deployment when the URL is missing."""
    with (
        mock.patch.object(historian_db, "settings", mock.MagicMock(DATABASE_URL=None)),
        _patch_historian_url(),
    ):
        readiness = await historian_db.check_database_readiness()

    assert readiness.configured is False
    assert readiness.reachable is False
    assert readiness.complete is False
    assert readiness.ready is False
    assert readiness.status == historian_db.DatabaseReadiness.STATUS_UNCONFIGURED
    assert readiness.reason == "DATABASE_UNCONFIGURED"
    assert readiness.missing_tables == []
    assert readiness.error == "no database URL resolved"


@pytest.mark.asyncio
async def test_readiness_unreachable_when_the_server_refuses_the_connection() -> None:
    """A connection that never answers reports the failure to reach it."""
    with (
        mock.patch.object(historian_db, "settings", mock.MagicMock(DATABASE_URL="not-empty")),
        _patch_historian_url(
            error=ConnectionRefusedError("[Errno 111] Connect call failed ('127.0.0.1', 1)")
        ),
    ):
        readiness = await historian_db.check_database_readiness()

    assert readiness.configured is True
    assert readiness.reachable is False
    assert readiness.complete is False
    assert readiness.ready is False
    assert readiness.status == historian_db.DatabaseReadiness.STATUS_UNREACHABLE
    assert readiness.reason == "DATABASE_UNREACHABLE"
    assert readiness.error is not None
    assert readiness.missing_tables == []


@pytest.mark.asyncio
async def test_readiness_missing_tables_after_empty_schema() -> None:
    """A reachable database that never ran a migration names every missing table."""
    expected = sorted(historian_db.get_expected_tables())
    with (
        mock.patch.object(historian_db, "settings", mock.MagicMock(DATABASE_URL="not-empty")),
        _patch_historian_url(tables=[]),
    ):
        readiness = await historian_db.check_database_readiness()

    assert readiness.configured is True
    assert readiness.reachable is True
    assert readiness.complete is False
    assert readiness.ready is False
    assert readiness.status == historian_db.DatabaseReadiness.STATUS_SCHEMA_MISSING
    assert readiness.reason == "DATABASE_SCHEMA_MISSING"
    assert readiness.missing_tables == expected


@pytest.mark.asyncio
async def test_readiness_complete_when_every_table_exists() -> None:
    """A database that holds every table at the head revision passes the gate."""
    expected = sorted(historian_db.get_expected_tables())
    with (
        mock.patch.object(historian_db, "settings", mock.MagicMock(DATABASE_URL="not-empty")),
        _patch_historian_url(tables=expected, revisions=[EXPECTED_HEAD_REVISION]),
    ):
        readiness = await historian_db.check_database_readiness()

    assert readiness.configured is True
    assert readiness.reachable is True
    assert readiness.complete is True
    assert readiness.ready is True
    assert readiness.status == historian_db.DatabaseReadiness.STATUS_COMPLETE
    # A passing evaluation carries no failure reason at all.
    assert readiness.reason is None
    assert readiness.current_revision == EXPECTED_HEAD_REVISION
    assert readiness.expected_revision == EXPECTED_HEAD_REVISION


@pytest.mark.asyncio
async def test_readiness_as_state_lists_every_table() -> None:
    """The state that the endpoint sends carries the expected table names."""
    expected = sorted(historian_db.get_expected_tables())
    with (
        mock.patch.object(historian_db, "settings", mock.MagicMock(DATABASE_URL="not-empty")),
        _patch_historian_url(tables=expected, revisions=[EXPECTED_HEAD_REVISION]),
    ):
        readiness = await historian_db.check_database_readiness()

    state = readiness.as_state()
    assert state["tables"] == expected
    assert state["configured"] is True
    assert state["reachable"] is True
    assert state["complete"] is True
    assert "missing_tables" not in state
    assert state["current_revision"] == EXPECTED_HEAD_REVISION
    assert state["expected_revision"] == EXPECTED_HEAD_REVISION


# --------------------------------------------------------------------------
# The revision gate: the table list alone cannot see a stale database
# --------------------------------------------------------------------------


def test_the_expected_revision_is_the_head_of_the_migration_graph() -> None:
    """The release expects the head of the migration scripts, and only that.

    The literal revision is asserted next to the head of the graph, so that a
    migration added to the chain without a release update fails the suite
    instead of silently moving the expectation.
    """
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    assert historian_db.get_expected_revision() == EXPECTED_HEAD_REVISION

    script = ScriptDirectory.from_config(Config(str(historian_db.ALEMBIC_INI_PATH)))
    assert tuple(script.get_heads()) == (EXPECTED_HEAD_REVISION,)


@pytest.mark.asyncio
async def test_readiness_unknown_revision_when_the_version_table_is_empty() -> None:
    """A database with every table but no recorded revision is not complete."""
    expected = sorted(historian_db.get_expected_tables())
    with (
        mock.patch.object(historian_db, "settings", mock.MagicMock(DATABASE_URL="not-empty")),
        _patch_historian_url(tables=expected, revisions=[]),
    ):
        readiness = await historian_db.check_database_readiness()

    assert readiness.configured is True
    assert readiness.reachable is True
    assert readiness.complete is False
    assert readiness.ready is False
    assert readiness.status == historian_db.DatabaseReadiness.STATUS_REVISION_UNKNOWN
    assert readiness.reason == "DATABASE_MIGRATION_UNKNOWN"
    assert readiness.missing_tables == []
    assert readiness.current_revision is None


@pytest.mark.asyncio
async def test_readiness_mismatch_when_the_revision_is_behind_the_head() -> None:
    """A database that holds every table at an older revision is not complete."""
    expected = sorted(historian_db.get_expected_tables())
    with (
        mock.patch.object(historian_db, "settings", mock.MagicMock(DATABASE_URL="not-empty")),
        _patch_historian_url(tables=expected, revisions=[INTERMEDIATE_REVISION]),
    ):
        readiness = await historian_db.check_database_readiness()

    assert readiness.configured is True
    assert readiness.reachable is True
    assert readiness.complete is False
    assert readiness.ready is False
    assert readiness.status == historian_db.DatabaseReadiness.STATUS_REVISION_MISMATCH
    assert readiness.reason == "DATABASE_MIGRATION_MISMATCH"
    # The table list is complete: only the revision is behind, and both
    # revisions are named so that the operator sees how far behind it is.
    assert readiness.missing_tables == []
    assert readiness.current_revision == INTERMEDIATE_REVISION
    assert readiness.expected_revision == EXPECTED_HEAD_REVISION


@pytest.mark.asyncio
async def test_readiness_mismatch_when_the_expected_revision_cannot_be_read() -> None:
    """A release whose migration scripts cannot be read never reports complete."""
    expected = sorted(historian_db.get_expected_tables())
    with (
        mock.patch.object(historian_db, "settings", mock.MagicMock(DATABASE_URL="not-empty")),
        mock.patch.object(historian_db, "get_expected_revision", lambda: None),
        _patch_historian_url(tables=expected, revisions=[EXPECTED_HEAD_REVISION]),
    ):
        readiness = await historian_db.check_database_readiness()

    assert readiness.complete is False
    assert readiness.ready is False
    assert readiness.status == historian_db.DatabaseReadiness.STATUS_REVISION_MISMATCH
    assert readiness.reason == "DATABASE_MIGRATION_MISMATCH"
    assert readiness.error is not None


# --------------------------------------------------------------------------
# Endpoint behavior of the readiness probe
# --------------------------------------------------------------------------


def _health_module_probe() -> Any:
    """Return a patch of the readiness function in the health router module."""
    module = __import__("backend.app.api.health", fromlist=["check_database_readiness"])
    return mock.patch.object(
        module, "check_database_readiness", historian_db.check_database_readiness
    )


def test_readiness_endpoint_reports_not_ready(client: TestClient) -> None:
    """The endpoint reports the reason the readiness gate failed."""
    with (
        mock.patch.object(historian_db, "settings", mock.MagicMock(DATABASE_URL="not-empty")),
        _patch_historian_url(tables=[]),
        _health_module_probe(),
    ):
        response = client.get("/health/readiness")

    assert response.status_code == 503
    data = response.json()
    assert data["status"] == "not_ready"
    assert data["database"] == "schema_missing"
    assert data["reason"] == "DATABASE_SCHEMA_MISSING"
    assert data["missing_tables"] == sorted(historian_db.get_expected_tables())


def test_readiness_endpoint_reports_complete(client: TestClient) -> None:
    """The endpoint stays 200 ready when the probe passes."""
    with (
        mock.patch.object(historian_db, "settings", mock.MagicMock(DATABASE_URL="not-empty")),
        _patch_historian_url(
            tables=sorted(historian_db.get_expected_tables()),
            revisions=[EXPECTED_HEAD_REVISION],
        ),
        _health_module_probe(),
    ):
        response = client.get("/health/readiness")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ready"
    assert data["database"] == "complete"
    assert data["current_revision"] == EXPECTED_HEAD_REVISION
    assert data["expected_revision"] == EXPECTED_HEAD_REVISION


def test_readiness_endpoint_names_the_revision_mismatch(client: TestClient) -> None:
    """A stale revision answers 503 and names both revisions."""
    with (
        mock.patch.object(historian_db, "settings", mock.MagicMock(DATABASE_URL="not-empty")),
        _patch_historian_url(
            tables=sorted(historian_db.get_expected_tables()),
            revisions=[INTERMEDIATE_REVISION],
        ),
        _health_module_probe(),
    ):
        response = client.get("/health/readiness")

    assert response.status_code == 503
    data = response.json()
    assert data["status"] == "not_ready"
    assert data["database"] == "revision_mismatch"
    assert data["reason"] == "DATABASE_MIGRATION_MISMATCH"
    assert data["current_revision"] == INTERMEDIATE_REVISION
    assert data["expected_revision"] == EXPECTED_HEAD_REVISION
    # Every table exists, so the answer names the revision and not a table.
    assert "missing_tables" not in data


# --------------------------------------------------------------------------
# Integration tests of the probe and of the migration
# --------------------------------------------------------------------------


@pytest.fixture
def container(request, port: int) -> int:
    """Start a disposable empty TimescaleDB container for the duration of a test."""
    name = start_container(port)
    request.addfinalizer(lambda: stop_container(name))
    return port


#: The readiness probe opens one session through `AsyncSessionLocal`; this
#: helper reassembles the module's pieces, patches them for one call, and tears
#: them down again, so every call starts from a fresh connection pool.
async def _probe_snapshot(port: int, engine: Any, session_factory: Any) -> Any:
    """Board the readiness gate against ``port`` once and return the outcome."""
    with (
        mock.patch.object(historian_db, "engine", engine),
        mock.patch.object(historian_db, "AsyncSessionLocal", session_factory),
        mock.patch.object(
            historian_db,
            "settings",
            mock.MagicMock(
                DATABASE_URL=CONTAINER_URL_TEMPLATE.format(port=port, password=CONTAINER_PASSWORD)
            ),
        ),
    ):
        return await historian_db.check_database_readiness()


async def _probe_ready(port: int) -> Any:
    """Return the readiness of the database behind ``port`` at one snapshot.

    A container that just started its Postgres process answers an early
    connection with a reset, so the snapshot retries the same gaze until it
    either resolves the real state of the database or stops being transient.
    """
    engine, session_factory = engine_for(port)
    try:
        for _attempt in range(90):
            readiness = await _probe_snapshot(port, engine, session_factory)
            if readiness.status != historian_db.DatabaseReadiness.STATUS_UNREACHABLE:
                return readiness
            time.sleep(1)
        return readiness
    finally:
        await engine.dispose()


@pytest.mark.skipif(not docker_available(), reason="Docker is not available")
async def test_readiness_fails_without_migration(container) -> None:
    """Readiness reports the missing tables of a database that never migrated."""
    port = container

    readiness = await _probe_ready(port)

    assert readiness.ready is False
    assert readiness.status == historian_db.DatabaseReadiness.STATUS_SCHEMA_MISSING
    assert readiness.reason == "DATABASE_SCHEMA_MISSING"
    assert readiness.missing_tables == sorted(historian_db.get_expected_tables())
    assert list_tables(port) == []
    assert readiness.error is None


@pytest.mark.skipif(not docker_available(), reason="Docker is not available")
async def test_alembic_upgrade_restores_readiness(container) -> None:
    """An explicit migration run restores the readiness of the endpoint."""
    port = container

    # An empty database never ran a migration, so no prior revision is applied
    # and the first upgrade has to land cleanly.
    output = run_command_with_retries(
        ALEMBIC_COMMAND + ["upgrade", "001_initial_schema"],
        alembic_env(port),
    )
    tables = list_tables(port)
    assert tables == sorted(
        t for t in historian_db.get_expected_tables() if t not in ("users", "revoked_tokens")
    )

    # The readiness probe fails again until the next revision is applied: the
    # database moved one revision but still carries a missing table.
    readiness = await _probe_ready(port)
    assert readiness.ready is False
    assert readiness.status == historian_db.DatabaseReadiness.STATUS_SCHEMA_MISSING
    assert readiness.reason == "DATABASE_SCHEMA_MISSING"
    assert readiness.missing_tables == ["revoked_tokens", "users"]

    output = run_command_with_retries(
        ALEMBIC_COMMAND + ["upgrade", "002_user_accounts"],
        alembic_env(port),
    )
    assert "Running upgrade 001_initial_schema -> 002_user_accounts" in output

    # The identity table is there now, but the table the revocation store
    # writes into is not: the deployment is still incomplete, and the probe
    # names what is missing.
    readiness = await _probe_ready(port)
    assert readiness.ready is False
    assert readiness.status == historian_db.DatabaseReadiness.STATUS_SCHEMA_MISSING
    assert readiness.missing_tables == ["revoked_tokens"]

    output = run_command_with_retries(
        ALEMBIC_COMMAND + ["upgrade", "003_revoked_tokens"],
        alembic_env(port),
    )
    assert "Running upgrade 002_user_accounts -> 003_revoked_tokens" in output

    readiness = await _probe_ready(port)

    assert readiness.ready is True
    assert readiness.status == historian_db.DatabaseReadiness.STATUS_COMPLETE
    assert list_tables(port) == sorted(historian_db.get_expected_tables())


@pytest.mark.skipif(not docker_available(), reason="Docker is not available")
async def test_readiness_reports_a_stale_revision_that_still_holds_every_table(container) -> None:
    """A database that was stamped behind the head is not complete.

    This is the case the table list cannot see: every table the models
    declare exists, and the database is still behind the release. The
    revision gate is the only thing that catches it, so the probe has to
    answer ``revision_mismatch`` and name both revisions.
    """
    port = container

    run_command_with_retries(ALEMBIC_COMMAND + ["upgrade", "head"], alembic_env(port))
    assert list_tables(port) == sorted(historian_db.get_expected_tables())

    # Stamping rewrites the recorded revision without touching the schema,
    # which is exactly the state a stale deployment leaves behind.
    output = run_command_with_retries(
        ALEMBIC_COMMAND + ["stamp", INTERMEDIATE_REVISION],
        alembic_env(port),
    )
    assert INTERMEDIATE_REVISION in output
    assert list_tables(port) == sorted(historian_db.get_expected_tables())

    readiness = await _probe_ready(port)

    assert readiness.ready is False
    assert readiness.status == historian_db.DatabaseReadiness.STATUS_REVISION_MISMATCH
    assert readiness.reason == "DATABASE_MIGRATION_MISMATCH"
    assert readiness.missing_tables == []
    assert readiness.current_revision == INTERMEDIATE_REVISION
    assert readiness.expected_revision == EXPECTED_HEAD_REVISION


@pytest.mark.skipif(not docker_available(), reason="Docker is not available")
async def test_historian_writes_after_the_migration(container) -> None:
    """The historian has to write into the database readiness proved to host."""
    port = container

    output = run_command_with_retries(ALEMBIC_COMMAND + ["upgrade", "head"], alembic_env(port))
    # The migration has to have reached the head: a run that stopped earlier
    # leaves a database that is not the one the rest of the test writes into.
    assert "Running upgrade 002_user_accounts -> 003_revoked_tokens" in output
    readiness = await _probe_ready(port)
    assert readiness.ready is True
    assert readiness.status == historian_db.DatabaseReadiness.STATUS_COMPLETE

    engine, session_factory = engine_for(port)
    with (
        mock.patch.object(historian_db, "engine", engine),
        mock.patch.object(historian_db, "AsyncSessionLocal", session_factory),
        mock.patch.object(
            historian_db,
            "settings",
            mock.MagicMock(
                DATABASE_URL=CONTAINER_URL_TEMPLATE.format(port=port, password=CONTAINER_PASSWORD)
            ),
        ),
    ):
        service = HistorianService()
        service.record_telemetry(
            tag_id="bms_1_soc",
            equipment_id="battery_container_1",
            val_float=12.5,
            unit="percent",
            timestamp_ns=1700000000000000000,
            source_timestamp_ns=1700000000000000000,
            quality="GOOD",
            source_type="SIMULATED",
            simulation_run_id="RUN_001",
        )
        session = session_factory()
        written = await service.flush_buffer_to_db(session)
        await engine.dispose()

    assert written.telemetry == 1
    assert count_rows(port, "telemetry_data") == 1
    assert list_tables(port) == sorted(historian_db.get_expected_tables())
