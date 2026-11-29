"""The account-level lockout of the login path.

The lockout is the shared backstop of the platform: the rate limiter lives in
the memory of one process and a cluster shares none of it, while the counter
of the account lives in the database and every instance of the deployment
sees the same number. It is also the only thing that stops an attacker who
rotates client identities, because each of those identities gets a fresh
throttle budget.

The tests below come in two kinds:

* the **unit** tests read the statement the repository issues and the value it
  returns, so that the shape of the write is pinned down: one atomic
  statement, a duration in seconds, a threshold that is never crossed by a
  single failure, and a failure that is reported instead of swallowed;
* the **integration** tests run against a real PostgreSQL, because the
  properties that matter here — that the increment is atomic, that
  ``make_interval`` builds the lock in the database, that an expired lock is
  cleared — are properties of the database and not of a stub that reproduces
  them by hand.
"""

import asyncio
import datetime
from typing import Any

import pytest
from passlib.hash import pbkdf2_sha256
from sqlalchemy import TextClause, text
from sqlalchemy.exc import OperationalError

from backend.app.core.authentication import AuthenticationResult, AuthenticationService
from backend.app.core.config import settings
from backend.app.core.limits import AuthenticationRateLimiter
from backend.app.core.users import UserRepository, UserStoreUnavailableError
from backend.app.historian.models import UserAccountModel
from tests.postgres_container import (
    ALEMBIC_COMMAND,
    alembic_env,
    docker_available,
    engine_for,
    free_port,
    run_command_with_retries,
    start_container,
    stop_container,
)

#: The account the integration tests lock and unlock.
ACCOUNT = "observer"

#: The threshold and the duration of the lockout under test. The threshold is
#: deliberately above one: a lockout that starts at the first failure would
#: lock every account that is ever mistyped.
THRESHOLD = 5
LOCKOUT_SECONDS = 900


# --------------------------------------------------------------------------
# The shape of the statement the repository issues
# --------------------------------------------------------------------------


class _StubMappings:
    """The mapping view of a result, as the repository reads a RETURNING clause."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def first(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None


class _StubResult:
    """The result of a stubbed statement."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def mappings(self) -> _StubMappings:
        return _StubMappings(self._rows)


class _StubSession:
    """A session that records what the repository asked it to do."""

    def __init__(self, rows: list[dict[str, Any]] | None = None, error: Exception | None = None):
        self._rows = rows or []
        self._error = error
        self.statements: list[Any] = []
        self.parameters: list[Any] = []
        self.commits = 0
        self.rollbacks = 0

    async def execute(self, statement: Any, parameters: Any = None) -> _StubResult:
        self.statements.append(statement)
        self.parameters.append(parameters)
        if self._error is not None:
            raise self._error
        return _StubResult(self._rows)

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


def _sql(statement: Any) -> str:
    """Return the statement as one line, so that an assertion can read it."""
    return " ".join(str(statement).split())


@pytest.mark.asyncio
async def test_the_counter_is_written_in_one_atomic_statement() -> None:
    """The counter and the lock are updated by a single statement.

    A read-modify-write would lose an increment when two requests fail at
    the same moment, and it would evaluate the lock against a value another
    request had already changed. The single statement is what makes the
    counter safe under concurrency.
    """
    session = _StubSession(rows=[{"failed_login_attempts": 3, "locked_until": None}])
    repo = UserRepository(session)

    count = await repo.record_failed_login(
        "observer", lockout_seconds=LOCKOUT_SECONDS, threshold=THRESHOLD
    )

    assert count == 3
    assert len(session.statements) == 1
    statement = session.statements[0]
    assert isinstance(statement, TextClause)
    sql = _sql(statement)
    assert sql.startswith("UPDATE users")
    # The old value is never read: the two SET expressions read it from the
    # row the statement itself updates.
    assert "SELECT" not in sql
    assert "RETURNING failed_login_attempts, locked_until" in sql
    assert session.commits == 1


@pytest.mark.asyncio
async def test_the_lock_is_evaluated_against_the_threshold() -> None:
    """The lock is set when the counter reaches the threshold, and not before."""
    session = _StubSession(rows=[{"failed_login_attempts": 1, "locked_until": None}])
    repo = UserRepository(session)

    await repo.record_failed_login("observer", lockout_seconds=LOCKOUT_SECONDS, threshold=THRESHOLD)

    sql = _sql(session.statements[0])
    assert "failed_login_attempts + 1 >= :threshold" in sql


@pytest.mark.asyncio
async def test_the_lockout_duration_is_written_in_seconds() -> None:
    """The duration crosses no minute boundary by hand.

    The database builds the interval itself, so the arithmetic happens in
    the units the database stores and the platform never has to convert a
    value between seconds and minutes.
    """
    session = _StubSession(rows=[{"failed_login_attempts": 1, "locked_until": None}])
    repo = UserRepository(session)

    await repo.record_failed_login("observer", lockout_seconds=LOCKOUT_SECONDS, threshold=THRESHOLD)

    sql = _sql(session.statements[0])
    assert "make_interval(secs =>" in sql
    assert "minutes" not in sql
    assert session.parameters[0] == {
        "username": "observer",
        "threshold": THRESHOLD,
        "lockout_seconds": LOCKOUT_SECONDS,
    }


@pytest.mark.asyncio
async def test_the_counter_reports_an_account_that_does_not_exist() -> None:
    """An unknown name matches no row, and that is not a failure.

    The counter of an account that does not exist is not written, so the
    unknown-user path stays as non-revealing as it is: nothing is created and
    nothing raises.
    """
    session = _StubSession(rows=[])
    repo = UserRepository(session)

    assert (
        await repo.record_failed_login(
            "nobody_example", lockout_seconds=LOCKOUT_SECONDS, threshold=THRESHOLD
        )
        is None
    )


@pytest.mark.asyncio
async def test_a_failed_counter_write_is_reported_and_rolled_back() -> None:
    """A write that fails is reported, and the transaction is discarded.

    The failure must not disappear: a counter that is silently not written
    leaves the account unprotected while the platform believes it is
    counting.
    """
    session = _StubSession(
        error=OperationalError("UPDATE users", {}, Exception("the store is down"))
    )
    repo = UserRepository(session)

    with pytest.raises(UserStoreUnavailableError):
        await repo.record_failed_login(
            "observer", lockout_seconds=LOCKOUT_SECONDS, threshold=THRESHOLD
        )

    assert session.rollbacks == 1
    assert session.commits == 0


@pytest.mark.asyncio
async def test_a_success_clears_the_counter_and_the_lock() -> None:
    """The reset is one statement, and it clears both the counter and the lock."""
    session = _StubSession(rows=[{"username": "observer"}])
    repo = UserRepository(session)

    assert await repo.record_successful_login("observer") is True

    assert len(session.statements) == 1
    sql = _sql(session.statements[0])
    assert "failed_login_attempts = 0" in sql
    assert "locked_until = NULL" in sql
    assert "last_login_at = now()" in sql


@pytest.mark.asyncio
async def test_a_reset_of_an_account_that_does_not_exist_is_not_a_failure() -> None:
    """A reset that matched no row reports that, and does not raise."""
    session = _StubSession(rows=[])
    repo = UserRepository(session)

    assert await repo.record_successful_login("nobody_example") is False


# --------------------------------------------------------------------------
# The behaviour against a real PostgreSQL
# --------------------------------------------------------------------------


@pytest.fixture
def port() -> int:
    """A local port the test can bind to without colliding with anything."""
    return free_port()


@pytest.fixture
def migrated_container(request, port: int) -> int:
    """Start a disposable container that carries the identity table.

    The migration to the revision that creates the identity table is run
    the way the deployment's ``migrate`` service runs it, so that the table
    the test writes into is the table the release creates.
    """
    name = start_container(port)
    request.addfinalizer(lambda: stop_container(name))
    output = run_command_with_retries(
        ALEMBIC_COMMAND + ["upgrade", "002_user_accounts"], alembic_env(port)
    )
    assert "Running upgrade 001_initial_schema -> 002_user_accounts" in output
    return port


@pytest.fixture
async def identity_store(migrated_container: int) -> Any:
    """Yield the session factory of a store that holds one known account."""
    engine, session_factory = engine_for(migrated_container)
    try:
        async with session_factory() as session:
            session.add(
                UserAccountModel(
                    username=ACCOUNT,
                    hashed_password=pbkdf2_sha256.hash("the_right_password"),
                    role="OBSERVER",
                    is_active=True,
                    created_at=datetime.datetime.now(datetime.UTC),
                )
            )
            await session.commit()
        yield session_factory
    finally:
        await engine.dispose()


async def _account_state(session_factory: Any) -> tuple[int, datetime.datetime | None]:
    """Return the counter and the lock of the account under test."""
    async with session_factory() as session:
        result = await session.execute(
            text(
                "SELECT failed_login_attempts, locked_until FROM users WHERE username = :username"
            ),
            {"username": ACCOUNT},
        )
        row = result.one()
        return int(row[0]), row[1]


async def _record_failure(session_factory: Any, threshold: int = THRESHOLD) -> int | None:
    """Record one failed attempt against the account under test."""
    async with session_factory() as session:
        return await UserRepository(session).record_failed_login(
            ACCOUNT, lockout_seconds=LOCKOUT_SECONDS, threshold=threshold
        )


@pytest.mark.skipif(not docker_available(), reason="Docker is not available")
async def test_the_first_failure_does_not_lock_the_account(identity_store: Any) -> None:
    """A single wrong password never locks an account.

    An account that locks on its first failure is a denial-of-service
    weapon against every known username: one wrong guess would be enough.
    """
    count = await _record_failure(identity_store)

    assert count == 1
    attempts, locked_until = await _account_state(identity_store)
    assert attempts == 1
    assert locked_until is None


@pytest.mark.skipif(not docker_available(), reason="Docker is not available")
async def test_the_threshold_failure_locks_the_account(identity_store: Any) -> None:
    """The account is locked by the threshold-th failure, and not before."""
    for expected in range(1, THRESHOLD + 1):
        count = await _record_failure(identity_store)

        assert count == expected
        attempts, locked_until = await _account_state(identity_store)
        assert attempts == expected
        if expected < THRESHOLD:
            assert locked_until is None
        else:
            assert locked_until is not None
            remaining = (locked_until - datetime.datetime.now(datetime.UTC)).total_seconds()
            assert 0 < remaining <= LOCKOUT_SECONDS


@pytest.mark.skipif(not docker_available(), reason="Docker is not available")
async def test_an_expired_lockout_starts_the_counter_again(identity_store: Any) -> None:
    """An expired lock is cleared, and the account needs a fresh run of failures.

    The counter that is reset because the lockout expired can never
    immediately re-lock the account: the first failure after the expiry is
    the first failure of the next run.
    """
    for _ in range(THRESHOLD):
        await _record_failure(identity_store)

    async with identity_store() as session:
        await session.execute(
            text(
                "UPDATE users SET locked_until = now() - interval '1 second' "
                "WHERE username = :username"
            ),
            {"username": ACCOUNT},
        )
        await session.commit()

    count = await _record_failure(identity_store)

    assert count == 1
    attempts, locked_until = await _account_state(identity_store)
    assert attempts == 1
    assert locked_until is None


@pytest.mark.skipif(not docker_available(), reason="Docker is not available")
async def test_a_success_resets_the_counter_and_the_lock(identity_store: Any) -> None:
    """A success clears the counters, so the next failure starts from zero."""
    for _ in range(THRESHOLD):
        await _record_failure(identity_store)

    async with identity_store() as session:
        assert await UserRepository(session).record_successful_login(ACCOUNT) is True

    attempts, locked_until = await _account_state(identity_store)
    assert attempts == 0
    assert locked_until is None


@pytest.mark.skipif(not docker_available(), reason="Docker is not available")
async def test_concurrent_failures_do_not_lose_an_increment(identity_store: Any) -> None:
    """Concurrent failures are counted one by one, never lost.

    The increment is atomic in the database: every statement that runs
    against the row waits for the one before it, and every one of them adds
    exactly one to the counter.
    """
    await asyncio.gather(
        *[_record_failure(identity_store, threshold=1000) for _ in range(10)],
    )

    attempts, _locked_until = await _account_state(identity_store)
    assert attempts == 10


@pytest.mark.skipif(not docker_available(), reason="Docker is not available")
async def test_the_service_locks_the_account_only_after_the_threshold(
    identity_store: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The login path locks the account on the threshold-th failure.

    The first failures are rejected credentials, and the account is only
    locked once the counter reaches the threshold — and the lock is then
    what the next attempt reads.
    """
    monkeypatch.setattr(settings, "LOGIN_ACCOUNT_LOCKOUT_THRESHOLD", 3)
    monkeypatch.setattr(settings, "LOGIN_ACCOUNT_LOCKOUT_SECONDS", LOCKOUT_SECONDS)
    service = AuthenticationService(
        AuthenticationRateLimiter(max_attempts=100, lockout_seconds=600)
    )

    for expected in range(1, 4):
        async with identity_store() as session:
            result = await service.login(ACCOUNT, "wrong_password", session=session)

        assert result.status == AuthenticationResult.STATUS_INVALID_CREDENTIALS
        attempts, locked_until = await _account_state(identity_store)
        assert attempts == expected
        if expected < 3:
            assert locked_until is None

    # The third failure locked the account: the next attempt reads the lock
    # and is refused before the credential is even evaluated.
    async with identity_store() as session:
        result = await service.login(ACCOUNT, "wrong_password", session=session)

    assert result.status == AuthenticationResult.STATUS_ACCOUNT_LOCKED
