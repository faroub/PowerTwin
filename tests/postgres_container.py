"""A disposable PostgreSQL container for the tests that need a real database.

Some of the behaviour of the platform cannot be honest with a fake: the
atomicity of a counter that concurrent requests update, the semantics of
``make_interval`` in the database itself, the lock that a row carries. Those
are the properties of PostgreSQL, and a stub that reproduces them by hand
proves only that the stub agrees with itself.

The tests that need them therefore start a disposable TimescaleDB container,
run the real migrations against it and drive the real repository. The
container is removed when the test ends, and every test that uses it is
skipped when no Docker daemon is available.

The module is not a test module: pytest collects ``test_*.py`` only, so
these helpers are shared by the test modules that need them and are never
collected as tests of their own.
"""

import os
import socket
import subprocess
import sys
import time
import uuid
from typing import Any

#: The pinned image of a real TimescaleDB. The tests have to compare against
#: the schema of the store the application really talks to.
TIMESCALEDB_IMAGE = (
    "timescale/timescaledb@sha256:5d7a2f9d9d593315368338aa6054fda37d7707b4a12a912e30dcb7523385e2b4"
)

#: The migration tool, run the way the deployment's ``migrate`` service runs it.
ALEMBIC_COMMAND = [sys.executable, "-m", "alembic", "-c", "backend/alembic.ini"]

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: The password of the disposable container. It is not a credential: the
#: container listens on the loopback interface and exists for the duration of
#: one test.
CONTAINER_PASSWORD = "pt-test-not-a-credential"

CONTAINER_URL_TEMPLATE = "postgresql+asyncpg://postgres:{password}@127.0.0.1:{port}/powertwin_db"


def docker_available() -> bool:
    """Return whether a running Docker daemon that the test can spawn."""
    try:
        result = subprocess.run(
            ["docker", "info", "--format", "ID"],
            capture_output=True,
            text=True,
            timeout=20,
            check=True,
        )
        return result.stdout.strip() != ""
    except (subprocess.SubprocessError, FileNotFoundError, OSError):
        return False


def free_port() -> int:
    """Return the first free local port of the host."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def run_command(command: list[str], env: dict[str, str]) -> str:
    """Run a process with the recorded environment and return what it printed."""
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        env=env,
    )
    return result.stdout + result.stderr


def run_command_with_retries(command: list[str], env: dict[str, str]) -> str:
    """Run a command, retaking an airline-style transient failure.

    A container that just opened its port and a database that is still
    checking its signal can reject one launch of the migration tool; a
    deliberate operator would retry the command in that case, and the test
    does the same.

    The exit code is the signal, not a list of phrases in the output: a
    failure that no phrase list can predict — a reset connection, a server
    that is still starting up, a dropped backend — would otherwise be
    mistaken for a completed run and leave the database half migrated. The
    output of the last attempt is returned either way, so a failure that
    survives the retries reaches the assertion of the test instead of
    disappearing here.
    """
    output = ""
    for _attempt in range(12):
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            env=env,
        )
        output = result.stdout + result.stderr
        if result.returncode == 0:
            return output
        time.sleep(1)
    return output


def container_ready(name: str, port: int) -> bool:
    """Return whether the server inside the container answers on ``port``."""
    result = subprocess.run(
        ["docker", "exec", name, "sh", "-c", "pg_isready -U postgres -d powertwin_db"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if result.returncode != 0:
        return False

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        try:
            sock.connect(("127.0.0.1", port))
        except OSError:
            # The server process is up but the host port is not yet bound;
            # the probe must not start while the connection is still refused.
            return False
        return True


def start_container(port: int) -> str:
    """Start a disposable empty TimescaleDB container at ``port`` and name it."""
    name = f"pt-test-{uuid.uuid4().hex[:8]}"
    environment = {
        "POSTGRES_USER": "postgres",
        "POSTGRES_PASSWORD": CONTAINER_PASSWORD,
        "POSTGRES_DB": "powertwin_db",
    }
    run_command(
        [
            "docker",
            "run",
            "-d",
            "--name",
            name,
            "-p",
            f"127.0.0.1:{port}:5432",
            "-e",
            f"POSTGRES_USER={environment['POSTGRES_USER']}",
            "-e",
            f"POSTGRES_PASSWORD={environment['POSTGRES_PASSWORD']}",
            "-e",
            f"POSTGRES_DB={environment['POSTGRES_DB']}",
            TIMESCALEDB_IMAGE,
        ],
        dict(os.environ, **environment),
    )

    for _ in range(90):
        if container_ready(name, port):
            return name
        time.sleep(1)
    raise RuntimeError(f"The container {name} did not become ready in time")


def stop_container(name: str) -> None:
    """Remove a container the test process no longer needs."""
    run_command(["docker", "rm", "-f", name], {})


def engine_for(port: int) -> Any:
    """Return a detached engine and session factory for a given local port."""
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    target_url = CONTAINER_URL_TEMPLATE.format(port=port, password=CONTAINER_PASSWORD)
    engine = create_async_engine(
        target_url,
        echo=False,
        future=True,
        pool_pre_ping=True,
        connect_args={"timeout": 5},
    )
    session_factory = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    return engine, session_factory


def alembic_env(port: int, env: dict[str, str] | None = None) -> dict[str, str]:
    """Build the environment the alembic run reads against ``port``."""
    base = {
        "POSTGRES_USER": "postgres",
        "POSTGRES_PASSWORD": CONTAINER_PASSWORD,
        "POSTGRES_SERVER": "127.0.0.1",
        "POSTGRES_PORT": str(port),
        "POSTGRES_DB": "powertwin_db",
        "PYTHONPATH": REPO_ROOT,
    }
    base.update(env or {})
    return base


def list_tables(port: int) -> list[str]:
    """Return the public tables of the database behind ``port`` sorted."""
    result = subprocess.run(
        [
            "psql",
            "-h",
            "127.0.0.1",
            "-p",
            str(port),
            "-U",
            "postgres",
            "-d",
            "powertwin_db",
            "-t",
            "-c",
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'",
        ],
        capture_output=True,
        text=True,
        env=dict(os.environ, PGPASSWORD=CONTAINER_PASSWORD),
    )
    return sorted(row.strip() for row in result.stdout.splitlines() if row.strip())


def count_rows(port: int, table: str) -> int:
    """Return the row count of ``table`` of the database behind ``port``."""
    result = subprocess.run(
        [
            "psql",
            "-h",
            "127.0.0.1",
            "-p",
            str(port),
            "-U",
            "postgres",
            "-d",
            "powertwin_db",
            "-t",
            "-c",
            f"SELECT count(*) FROM {table}",
        ],
        capture_output=True,
        text=True,
        env=dict(os.environ, PGPASSWORD=CONTAINER_PASSWORD),
    )
    return int(result.stdout.strip())
