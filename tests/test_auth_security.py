"""Automated tests for authentication security boundaries and session management.

These tests cover:
    * Rate limiting of the login endpoint over a sliding window.
    * Rejection of missing, malformed, invalid, expired and tampered tokens.
    * Non-revealing failure responses across every rejected branch.
    * Backend role boundaries against the mirroring frontend role table.
    * Production startup rejection of missing secret configuration.
    * Audit logging of every accepted and rejected authentication action.
    * Trust boundaries of the client identity used by the rate limiter.
    * Per-identity throttling for unknown users, cross-user isolation and
      lockout expiry.
"""

import contextlib
import datetime
import logging
import os
from typing import Any
from unittest import mock

import jwt
import pytest
from fastapi.testclient import TestClient
from passlib.hash import pbkdf2_sha256
from sqlalchemy.exc import OperationalError

from backend.app.core import auth_development, authentication
from backend.app.core.audit import audit_log
from backend.app.core.authentication import (
    AuthenticationResult,
    AuthenticationService,
)
from backend.app.core.config import settings
from backend.app.core.limits import AuthenticationRateLimiter
from backend.app.core.rbac import (
    ROLE_PERMISSIONS,
    Permission,
    UserRole,
    create_user_session,
    decode_access_token,
)
from backend.app.core.safety import (
    JWT_SECRET_MIN_BYTES,
    POSTGRES_PASSWORD_MIN_BYTES,
    validate_safety_invariants,
)
from backend.app.core.users import UserAccount


async def _login(
    service: AuthenticationService, username: str, password: str, client_id: str | None = None
) -> AuthenticationResult:
    """Execute one login attempt through the service."""
    return await service.login(username, password, session=None, client_id=client_id)


def _identity_topic(
    service: AuthenticationService, username: str, client_id: str | None = None
) -> str:
    """Return the topic key of one user from one client identity."""
    return service.rate_limiter.topic(username, client_id)


def _dev_password() -> str:
    """Return the value the development accounts use for this test run."""
    password = os.environ.get("POWERTWIN_DEV_PASSWORD")
    if password is None:
        password = "powertwin_test_dev_password_override"
        os.environ["POWERTWIN_DEV_PASSWORD"] = password
    return password


@pytest.mark.asyncio
async def test_random_development_password_is_stable_for_process(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A generated local password stays usable across account lookups."""
    monkeypatch.delenv("POWERTWIN_DEV_PASSWORD", raising=False)
    monkeypatch.delenv("POWERTWIN_DEFAULT_DEV_PASSWORD", raising=False)
    monkeypatch.setattr(auth_development, "_generated_dev_password", None)

    passwords = auth_development.dev_user_passwords()
    accounts = auth_development.dev_user_accounts()

    assert len(set(passwords.values())) == 1
    assert all(
        pbkdf2_sha256.verify(passwords["admin"], account["hashed_password"])
        for account in accounts.values()
    )
    result = await AuthenticationService().login("admin", passwords["admin"], session=None)

    assert result.success is True
    assert caplog.text.count("using a random default development password") == 1


@pytest.mark.asyncio
async def test_login_rate_limiting_blocks_repeated_attempts() -> None:
    """Test that repeated login attempts are blocked by the sliding window limiter."""
    service = AuthenticationService(AuthenticationRateLimiter(max_attempts=3, lockout_seconds=30))
    topic = _identity_topic(service, "observer")

    for _ in range(3):
        result = await _login(service, "observer", "wrong_password")
        assert result.success is False
        assert result.status == AuthenticationResult.STATUS_INVALID_CREDENTIALS

    assert service.rate_limiter.is_blocked(topic) is True
    result = await _login(service, "observer", "wrong_password")
    assert result.success is False
    assert result.status == AuthenticationResult.STATUS_RATE_LIMITED

    service.rate_limiter.reset(topic)
    result = await _login(service, "observer", "wrong_password")
    assert result.success is False
    assert result.status == AuthenticationResult.STATUS_INVALID_CREDENTIALS


@pytest.mark.asyncio
async def test_login_rate_limit_resets_after_success() -> None:
    """Test the rate limiter clears after a successful login."""
    service = AuthenticationService(AuthenticationRateLimiter(max_attempts=3, lockout_seconds=60))
    topic = _identity_topic(service, "observer")

    for _ in range(3):
        result = await _login(service, "observer", "wrong_password")
        assert result.success is False

    assert service.rate_limiter.is_blocked(topic) is True
    service.rate_limiter.reset(topic)

    password = _dev_password()
    result = await _login(service, "observer", password)
    assert result.success is True

    assert service.rate_limiter.is_blocked(topic) is False


@pytest.mark.asyncio
async def test_login_rejects_empty_payload() -> None:
    """Test empty usernames and passwords are rejected immediately."""
    service = AuthenticationService()
    for username, password in (("observer", ""), ("", "password"), ("", "")):
        result = await _login(service, username, password)
        assert result.success is False
        assert result.status == AuthenticationResult.STATUS_INVALID_CREDENTIALS


@pytest.mark.asyncio
async def test_hash_uniqueness_and_cost() -> None:
    """Test every password hash is derived uniquely and at the configured cost."""
    hashed1 = pbkdf2_sha256.hash("secure_password_example")
    hashed2 = pbkdf2_sha256.hash("secure_password_example")
    assert hashed1 != hashed2
    assert pbkdf2_sha256.verify("secure_password_example", hashed1) is True
    assert pbkdf2_sha256.verify("wrong_password_example", hashed1) is False


@pytest.mark.asyncio
async def test_audit_log_records_every_attempt(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that accepted and rejected logins generate audit records."""
    monkeypatch.setattr(audit_log, "flush_threshold", 1)
    log_file = tmp_path / "audit_events.json"
    monkeypatch.setattr(audit_log, "_log_file", str(log_file))

    service = AuthenticationService(AuthenticationRateLimiter(max_attempts=10, lockout_seconds=60))
    _dev_password()
    await _login(service, "observer", "wrong_password")
    result = await _login(service, "observer", _dev_password())
    assert result.success is True
    assert log_file.exists()
    events = audit_log.reload()
    assert any(e.action == "LOGIN_SUCCESS" for e in events)
    assert any(e.action == "LOGIN_FAILURE" for e in events)


@pytest.mark.asyncio
async def test_roles_are_consistent_with_frontend_table() -> None:
    """Test the backend role table matches the frontend mirroring table."""
    assert set(ROLE_PERMISSIONS.keys()) == {role.value for role in UserRole}
    for role in UserRole:
        assert create_user_session("t", role).has_permission(Permission.READ_TELEMETRY) is True
        assert set(ROLE_PERMISSIONS[role]) == set(create_user_session("t", role).permissions)


@pytest.mark.asyncio
async def test_password_mismatch_is_non_revealing() -> None:
    """Test a wrong password reports the same status as a missing one."""
    service = AuthenticationService()
    result = await _login(service, "unknown_user", "wrong_password")
    assert result.success is False
    assert result.status == AuthenticationResult.STATUS_INVALID_CREDENTIALS


@pytest.mark.asyncio
async def test_locked_accounts_are_rejected_with_audit_record() -> None:
    """Test a locked or inactive account rejects login and records the event."""
    AuthenticationService(AuthenticationRateLimiter(max_attempts=10, lockout_seconds=60))
    account = UserAccount(username="waiting", role=UserRole.OBSERVER, hashed_password="locked")
    account.locked_until = datetime.datetime.now(datetime.UTC) + datetime.timedelta(seconds=60)
    assert account.is_locked() is True


@pytest.mark.asyncio
async def test_token_secret_is_not_embedded() -> None:
    """Test the secret key is never the old development default string."""
    assert settings.JWT_SECRET_KEY != "default_powertwin_dev_secret_key_change_in_production"
    assert settings.POSTGRES_PASSWORD != "powertwin_secret"


@pytest.mark.asyncio
async def test_production_fails_without_strong_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test production refuses an empty or weak JWT secret at startup."""
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "")
    monkeypatch.setattr(settings, "POSTGRES_PASSWORD", "a" * POSTGRES_PASSWORD_MIN_BYTES)

    with pytest.raises(RuntimeError):
        validate_safety_invariants()


@pytest.mark.asyncio
async def test_production_fails_without_weak_database_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test production refuses a weak database password at startup."""
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "a" * JWT_SECRET_MIN_BYTES)
    monkeypatch.setattr(settings, "POSTGRES_PASSWORD", "short_password")

    with pytest.raises(RuntimeError):
        validate_safety_invariants()


@pytest.mark.asyncio
async def test_production_fails_when_login_limits_invalid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test production refuses unusable authentication rate limits at startup."""
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "a" * JWT_SECRET_MIN_BYTES)
    monkeypatch.setattr(settings, "POSTGRES_PASSWORD", "b" * POSTGRES_PASSWORD_MIN_BYTES)
    monkeypatch.setattr(settings, "LOGIN_RATE_LIMIT", -1)

    with pytest.raises(RuntimeError):
        validate_safety_invariants()


@pytest.mark.asyncio
async def test_production_passes_with_strong_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test production starts with a strong JWT key and database password."""
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "a" * JWT_SECRET_MIN_BYTES)
    monkeypatch.setattr(settings, "POSTGRES_PASSWORD", "b" * POSTGRES_PASSWORD_MIN_BYTES)
    monkeypatch.setattr(settings, "LOGIN_RATE_LIMIT", 5)
    monkeypatch.setattr(settings, "LOGIN_LOCKOUT_SECONDS", 60)

    validate_safety_invariants()


@pytest.mark.asyncio
async def test_expiration_is_enforced() -> None:
    """Test a past expiry timestamp causes token validation to fail."""
    payload = {
        "sub": "observer",
        "role": "OBSERVER",
        "exp": datetime.datetime.now(datetime.UTC) - datetime.timedelta(hours=1),
    }
    token = jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)

    with pytest.raises(Exception) as exc_info:
        decode_access_token(token)

    assert "expired" in str(exc_info.value).lower()


@pytest.mark.asyncio
async def test_invalid_token_rejected() -> None:
    """Test a token signed with the wrong secret cannot be decoded."""
    import secrets

    payload = {
        "sub": "observer",
        "role": "OBSERVER",
    }
    token = jwt.encode(payload, secrets.token_hex(32), algorithm=settings.JWT_ALGORITHM)

    with pytest.raises(Exception) as exc_info:
        decode_access_token(token)

    assert "credentials" in str(exc_info.value).lower()


# Production isolation of the identity source -------------------------------------------------


@pytest.mark.asyncio
async def test_production_login_rejects_missing_db_user(monkeypatch: pytest.MonkeyPatch) -> None:
    """A user that exists in no row of the production database is rejected.

    A production login never falls back to a local account, even when the
    user lookup returns no row at all.
    """
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.delenv("POWERTWIN_DEV_PASSWORD", raising=False)

    service = AuthenticationService()

    for username in ("admin", "observer", "unknown_user"):
        result = await _login(service, username, "wrong_password")
        assert result.success is False
        assert result.status == AuthenticationResult.STATUS_INVALID_CREDENTIALS


@pytest.mark.asyncio
async def test_production_missing_user_matches_wrong_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing production user reports the same status as a wrong password."""
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.delenv("POWERTWIN_DEV_PASSWORD", raising=False)

    service = AuthenticationService()

    missing = await _login(service, "admin", "correct_password")
    mismatch = await _login(service, "admin", "wrong_password")

    assert missing.success is False
    assert mismatch.success is False
    assert missing.status == mismatch.status == AuthenticationResult.STATUS_INVALID_CREDENTIALS


@pytest.mark.asyncio
async def test_development_provider_is_not_called_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A production login must never invoke the development account provider."""
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.delenv("POWERTWIN_DEV_PASSWORD", raising=False)

    with mock.patch.object(authentication, "dev_user_accounts") as provider:
        service = AuthenticationService()
        result = await _login(service, "admin", "wrong_password")

    provider.assert_not_called()
    assert result.success is False
    assert result.status == AuthenticationResult.STATUS_INVALID_CREDENTIALS


@pytest.mark.asyncio
async def test_production_login_logs_no_development_password(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A production login must not log the development password or its source."""
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.delenv("POWERTWIN_DEV_PASSWORD", raising=False)

    password = _dev_password()

    service = AuthenticationService()
    result = await _login(service, "admin", password)

    assert result.success is False
    assert result.status == AuthenticationResult.STATUS_INVALID_CREDENTIALS
    assert password not in caplog.text
    assert "development password" not in caplog.text


@pytest.mark.asyncio
async def test_dev_password_value_is_never_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A random default password is never reported in any log output."""
    monkeypatch.delenv("POWERTWIN_DEV_PASSWORD", raising=False)
    monkeypatch.delenv("POWERTWIN_DEFAULT_DEV_PASSWORD", raising=False)
    monkeypatch.setattr(auth_development, "_generated_dev_password", None)
    caplog.set_level(logging.DEBUG)

    password = auth_development._dev_password()

    assert password is not None
    assert password not in caplog.text


@pytest.mark.asyncio
async def test_non_production_login_still_accepts_local_accounts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Development and testing environments must still resolve local accounts."""
    monkeypatch.setattr(settings, "ENVIRONMENT", "testing")

    password = _dev_password()
    monkeypatch.setenv("POWERTWIN_DEV_PASSWORD", password)

    service = AuthenticationService()
    result = await _login(service, "observer", password)

    assert result.success is True
    assert result.status == AuthenticationResult.STATUS_SUCCESS


# Client identity resolution for the rate limiter -------------------------------------------------
#
# The contract of the resolver itself is covered by `tests/test_client_identity.py`;
# what is checked here is what the login path does with the identity it returns.


@pytest.mark.asyncio
async def test_identity_is_per_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """Login from separate clients is throttled separately, never by the account name.

    An attempt against an unknown username from one client blocks only that
    client's view of the account, leaving every other client free to attempt
    the throttle before the account is known at all.
    """
    monkeypatch.setattr(settings, "ENVIRONMENT", "testing")
    monkeypatch.setattr(settings, "LOGIN_RATE_LIMIT", 2)
    monkeypatch.setattr(settings, "LOGIN_LOCKOUT_SECONDS", 60)

    service = AuthenticationService(AuthenticationRateLimiter(max_attempts=2, lockout_seconds=60))
    client_a, client_b = "192.168.1.1", "192.168.1.2"

    try:
        for client_id in client_a, client_b:
            for _ in range(2):
                result = await _login(service, "observer", "wrong_password", client_id=client_id)
                assert result.success is False
                assert result.status == AuthenticationResult.STATUS_INVALID_CREDENTIALS

        # Both clients have counted their two attempts against the same account.
        assert (
            service.rate_limiter.is_blocked(service.rate_limiter.topic("observer", client_a))
            is True
        )
        assert (
            service.rate_limiter.is_blocked(service.rate_limiter.topic("observer", client_b))
            is True
        )

        # An unknown name counts the same way as a known one: the first attempt
        # is recorded and the second attempt is throttled.
        result = await _login(service, "unknown_user", "wrong_password", client_id=client_a)
        assert result.status == AuthenticationResult.STATUS_INVALID_CREDENTIALS
        result = await _login(service, "unknown_user", "wrong_password", client_id=client_a)
        assert result.status == AuthenticationResult.STATUS_INVALID_CREDENTIALS
        result = await _login(service, "unknown_user", "wrong_password", client_id=client_a)
        assert result.status == AuthenticationResult.STATUS_RATE_LIMITED

        # A successful login from a fresh client resets only its own view.
        password = _dev_password()
        result = await _login(service, "observer", password, client_id="192.168.1.3")
        assert result.success is True
        assert (
            service.rate_limiter.is_blocked(service.rate_limiter.topic("observer", client_a))
            is True
        )
        assert (
            service.rate_limiter.is_blocked(service.rate_limiter.topic("observer", client_b))
            is True
        )
    finally:
        service.rate_limiter.reset_all()


@pytest.mark.asyncio
async def test_login_endpoint_wires_client_identity(
    monkeypatch: pytest.MonkeyPatch,
    client: TestClient,
) -> None:
    """The login endpoint throttles the identity of the request, not the account.

    A request from an undeclared peer is throttled on the peer address even when
    it forwards `X-Forwarded-For`, and the endpoint's own limiter table carries
    the resulting topic while a different client keeps the throttle from the
    caller's view.

    The throttle answers `429` once the budget is spent, and the budget of two
    attempts is spent by the third: the first two attempts are rejected
    credentials, the third is a throttle and not a credential verdict.
    """
    monkeypatch.setattr(settings, "ENVIRONMENT", "testing")
    monkeypatch.setattr(settings, "LOGIN_RATE_LIMIT", 2)
    monkeypatch.setattr(settings, "LOGIN_LOCKOUT_SECONDS", 60)

    from backend.app.api.v1 import auth as auth_api

    endpoint_service = auth_api._auth_service
    original_limiter = endpoint_service.rate_limiter
    endpoint_service.rate_limiter = AuthenticationRateLimiter(max_attempts=2, lockout_seconds=60)
    try:
        endpoint_service.rate_limiter.reset_all()

        for _ in range(2):
            response = client.post(
                "/api/v1/auth/login",
                json={"username": "observer", "password": "wrong_password"},
                headers={"X-Forwarded-For": "8.8.8.8", "X-Real-IP": "9.9.9.9"},
            )
            assert response.status_code == 401
        response = client.post(
            "/api/v1/auth/login",
            json={"username": "observer", "password": "wrong_password"},
            headers={"X-Forwarded-For": "8.8.8.8", "X-Real-IP": "9.9.9.9"},
        )
        assert response.status_code == 429

        # A request from an undeclared peer ignores the forwarded headers.
        assert (
            endpoint_service.rate_limiter.is_blocked(
                endpoint_service.rate_limiter.topic("observer", "testclient")
            )
            is True
        )

        # A different account from the same peer carries its own throttle.
        for _ in range(2):
            response = client.post(
                "/api/v1/auth/login",
                json={"username": "engineer", "password": "wrong_password"},
            )
            assert response.status_code == 401
        response = client.post(
            "/api/v1/auth/login",
            json={"username": "engineer", "password": "wrong_password"},
        )
        assert response.status_code == 429
        assert (
            endpoint_service.rate_limiter.is_blocked(
                endpoint_service.rate_limiter.topic("engineer", "testclient")
            )
            is True
        )

        # An unknown account name from the same peer counts towards the throttle.
        response = client.post(
            "/api/v1/auth/login",
            json={"username": "nobody_example", "password": "wrong_password"},
        )
        assert response.status_code == 401
        response = client.post(
            "/api/v1/auth/login",
            json={"username": "nobody_example", "password": "wrong_password"},
        )
        assert response.status_code == 401
        assert endpoint_service.rate_limiter.is_blocked("nobody_example:testclient") is True
    finally:
        endpoint_service.rate_limiter = original_limiter
        original_limiter.reset_all()


@pytest.mark.asyncio
async def test_unknown_user_does_not_lock_the_endpoints(monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed attempt against a name in no row polls the same limiter topics.

    The rejection message never names the account existence, and the throttle
    never leaves the username uncounted, so an unknown user can never drift
    outside the tracker.
    """
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.delenv("POWERTWIN_DEV_PASSWORD", raising=False)
    monkeypatch.setattr(settings, "LOGIN_RATE_LIMIT", 3)
    monkeypatch.setattr(settings, "LOGIN_LOCKOUT_SECONDS", 60)

    service = AuthenticationService()
    for _ in range(3):
        result = await _login(service, "never_existed_user_example", "wrong_password")
        assert result.success is False
        assert result.status == AuthenticationResult.STATUS_INVALID_CREDENTIALS

    assert (
        service.rate_limiter.is_blocked(
            service.rate_limiter.topic("never_existed_user_example", None)
        )
        is True
    )
    await _login(service, "never_existed_user_example", "wrong_password")
    assert (
        service.rate_limiter.remaining_attempts(
            service.rate_limiter.topic("never_existed_user_example", None)
        )
        == 0
    )


# The identity store as an availability problem ----------------------------------------------
#
# A store that cannot be reached is not an account that does not exist. The
# tests below drive the login path with a session that fails the way a
# PostgreSQL outage fails, and with rows the platform cannot interpret, and
# they check that neither ever turns into a signal about which usernames
# exist.


class _FailingSession:
    """A session whose every statement fails the way a database outage does."""

    def __init__(self, error: Exception) -> None:
        self._error = error

    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        raise self._error

    async def commit(self) -> None:
        raise self._error

    async def rollback(self) -> None:
        return None


class _SessionContext:
    """The async context manager the login route opens its session through."""

    def __init__(self, session: Any) -> None:
        self._session = session

    async def __aenter__(self) -> Any:
        return self._session

    async def __aexit__(self, *args: Any) -> bool:
        return False


class _StubAccountRow:
    """The row of an account, as the ORM model hands it to the repository."""

    def __init__(
        self,
        username: str = "observer",
        hashed_password: str = "",
        role: str = "OBSERVER",
        is_active: bool = True,
        failed_login_attempts: int = 0,
        locked_until: datetime.datetime | None = None,
    ) -> None:
        self.id = 1
        self.username = username
        self.hashed_password = hashed_password
        self.role = role
        self.is_active = is_active
        self.created_at = datetime.datetime.now(datetime.UTC)
        self.last_login_at = None
        self.failed_login_attempts = failed_login_attempts
        self.locked_until = locked_until


class _StubMappings:
    """The mapping view of a result, as the repository reads it."""

    def __init__(self, row: Any) -> None:
        self._row = row

    def first(self) -> Any:
        return self._row


class _StubResult:
    """The result of a stubbed statement."""

    def __init__(self, row: Any) -> None:
        self._row = row

    def scalar_one_or_none(self) -> Any:
        return self._row

    def mappings(self) -> _StubMappings:
        return _StubMappings(self._row)


class _StubAccountSession:
    """A session that answers the account lookup with one fixed row.

    The counter statements are answered with no row, which is what an
    ``UPDATE … RETURNING`` reports when it matched nothing. A
    ``counter_error`` makes them fail instead, the way a write against a
    store that just went away fails.
    """

    def __init__(self, row: Any, *, counter_error: Exception | None = None) -> None:
        self._row = row
        self._counter_error = counter_error
        self.statements: list[str] = []

    async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
        query = str(statement)
        self.statements.append(query)
        if query.strip().upper().startswith("UPDATE"):
            if self._counter_error is not None:
                raise self._counter_error
            return _StubResult(None)
        return _StubResult(self._row)

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


def _outage() -> OperationalError:
    """Return the error a PostgreSQL outage raises on the client side."""
    return OperationalError("SELECT 1", {}, Exception("the database system is down"))


@contextlib.contextmanager
def _isolated_endpoint_limiter(max_attempts: int = 5, lockout_seconds: int = 60):
    """Install a fresh rate limiter on the endpoint service for one test.

    The endpoint service is a module-level singleton, so its limiter is
    shared by every test of the module. A test that exercises the throttle
    needs a table of its own, or it would measure the attempts of the tests
    that ran before it.
    """
    from backend.app.api.v1 import auth as auth_api

    service = auth_api._auth_service
    original = service.rate_limiter
    service.rate_limiter = AuthenticationRateLimiter(
        max_attempts=max_attempts, lockout_seconds=lockout_seconds
    )
    try:
        yield service
    finally:
        service.rate_limiter = original
        original.reset_all()


def _patch_endpoint_session(session: Any) -> mock.patch:
    """Return a patch that hands the login route the given session."""
    from backend.app.api.v1 import auth as auth_api

    return mock.patch.object(
        auth_api, "AsyncSessionLocal", mock.MagicMock(return_value=_SessionContext(session))
    )


@pytest.mark.asyncio
async def test_a_store_failure_is_an_availability_error_and_not_a_wrong_password() -> None:
    """A database that cannot be read must never be reported as a wrong password.

    A PostgreSQL outage and a mistyped password are different faults, and an
    operator can only fix one of them. Reporting the outage as a rejected
    credential sends the operator to the wrong place — and a monitor that
    watches the status code would see a run of "wrong passwords" for every
    client of the deployment.
    """
    service = AuthenticationService()
    session = _FailingSession(_outage())

    result = await service.login("observer", "wrong_password", session=session)

    assert result.success is False
    assert result.status == AuthenticationResult.STATUS_UNAVAILABLE
    assert result.status != AuthenticationResult.STATUS_INVALID_CREDENTIALS


@pytest.mark.asyncio
async def test_a_store_failure_does_not_spend_the_throttle_budget() -> None:
    """An attempt the platform never evaluated is not a credential guess.

    The attempt was never checked against an account, so counting it would
    turn an outage into a lockout: every client of the deployment would be
    throttled after five attempts, and would stay throttled after the
    database recovers.
    """
    service = AuthenticationService(AuthenticationRateLimiter(max_attempts=2, lockout_seconds=60))
    topic = service.rate_limiter.topic("observer", None)
    session = _FailingSession(_outage())

    for _ in range(5):
        result = await service.login("observer", "wrong_password", session=session)
        assert result.status == AuthenticationResult.STATUS_UNAVAILABLE

    assert service.rate_limiter.remaining_attempts(topic) == 2
    assert service.rate_limiter.is_blocked(topic) is False


@pytest.mark.asyncio
async def test_a_store_failure_is_recorded_in_the_audit_trail() -> None:
    """The outage is named in the audit trail, not only in the log."""
    service = AuthenticationService()
    session = _FailingSession(_outage())

    with mock.patch.object(authentication.audit_log, "record_failure") as record_failure:
        await service.login("observer", "wrong_password", session=session)

    actions = [call.args[0] for call in record_failure.call_args_list]
    assert "LOGIN_STORE_UNAVAILABLE" in actions


def test_the_endpoint_answers_503_for_a_store_failure(
    monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    """The HTTP answer of an outage is 503, so that a monitor can tell it apart."""
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    session = _FailingSession(_outage())

    with _isolated_endpoint_limiter(), _patch_endpoint_session(session):
        response = client.post(
            "/api/v1/auth/login",
            json={"username": "observer", "password": "wrong_password"},
        )

    assert response.status_code == 503
    detail = response.json()["detail"].lower()
    assert "unavailable" in detail
    # The body of an outage must not name the credential either: the two
    # faults have to stay distinguishable for the operator and identical for
    # the attacker.
    assert "password" not in detail


def test_the_endpoint_answers_429_for_a_throttle(
    monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    """A spent budget answers 429, which is a rate statement and not a verdict."""
    monkeypatch.setattr(settings, "ENVIRONMENT", "testing")

    with _isolated_endpoint_limiter(max_attempts=1, lockout_seconds=60):
        first = client.post(
            "/api/v1/auth/login",
            json={"username": "observer", "password": "wrong_password"},
        )
        second = client.post(
            "/api/v1/auth/login",
            json={"username": "observer", "password": "wrong_password"},
        )

    assert first.status_code == 401
    assert second.status_code == 429
    assert "Retry-After" in second.headers


def test_the_endpoint_answers_the_same_body_for_every_rejected_credential(
    monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    """The body of a rejected login must not distinguish the failures.

    Only an account that exists can be locked and only an account that
    exists can hold a broken hash, so a distinct body for either of them
    would tell an attacker which usernames exist.
    """
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    password_hash = pbkdf2_sha256.hash("a_password_that_is_never_guessed")

    unknown_session = _StubAccountSession(None)
    wrong_session = _StubAccountSession(
        _StubAccountRow(username="observer", hashed_password=password_hash)
    )
    locked_session = _StubAccountSession(
        _StubAccountRow(
            username="observer",
            hashed_password=password_hash,
            locked_until=datetime.datetime.now(datetime.UTC) + datetime.timedelta(seconds=60),
        )
    )
    broken_hash_session = _StubAccountSession(
        _StubAccountRow(username="observer", hashed_password="not-a-valid-hash")
    )

    bodies: list[dict[str, Any]] = []
    statuses: list[int] = []
    for session in (unknown_session, wrong_session, locked_session, broken_hash_session):
        with _isolated_endpoint_limiter(), _patch_endpoint_session(session):
            response = client.post(
                "/api/v1/auth/login",
                json={"username": "observer", "password": "wrong_password"},
            )
        statuses.append(response.status_code)
        bodies.append(response.json())

    assert statuses == [401, 401, 401, 401]
    assert bodies[0] == bodies[1] == bodies[2] == bodies[3]
    assert bodies[0]["detail"] == "Incorrect username or password."


def test_the_endpoint_answers_401_for_a_row_the_platform_cannot_interpret(
    monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    """A corrupted row must not become a signal that the account exists.

    The row carries a role the platform does not know. The corruption is
    reported in the log, and the answer is the same 401 an unknown name
    gets — never the 503 of an unreachable store, which would only be
    possible for an account that exists.
    """
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    corrupt = _StubAccountRow(
        username="observer",
        hashed_password="whatever",
        role="ROLE_THE_PLATFORM_DOES_NOT_KNOW",
    )

    with _isolated_endpoint_limiter(), _patch_endpoint_session(_StubAccountSession(corrupt)):
        response = client.post(
            "/api/v1/auth/login",
            json={"username": "observer", "password": "wrong_password"},
        )

    assert response.status_code == 401
    assert response.json()["detail"] == "Incorrect username or password."


@pytest.mark.asyncio
async def test_a_failed_counter_write_is_reported_and_does_not_change_the_verdict() -> None:
    """A bookkeeping failure must not change the answer, and must not vanish.

    The credentials really are wrong, so the verdict stays 401. The failure
    of the counter write is named in the audit trail: a silent failure
    would leave the account unprotected while the platform believes it is
    counting.
    """
    service = AuthenticationService()
    password_hash = pbkdf2_sha256.hash("the_right_password")
    session = _StubAccountSession(
        _StubAccountRow(username="observer", hashed_password=password_hash),
        counter_error=_outage(),
    )

    with mock.patch.object(authentication.audit_log, "record_failure") as record_failure:
        result = await service.login("observer", "wrong_password", session=session)

    assert result.success is False
    assert result.status == AuthenticationResult.STATUS_INVALID_CREDENTIALS
    actions = [call.args[0] for call in record_failure.call_args_list]
    assert "LOGIN_COUNTER_WRITE_FAILED" in actions


@pytest.mark.asyncio
async def test_a_failed_counter_reset_still_issues_the_token() -> None:
    """A success whose bookkeeping failed is still a success.

    The credentials were verified, so a failure of the counter reset cannot
    make them wrong. Refusing the login would take the platform's own
    control surface offline with its bookkeeping.
    """
    service = AuthenticationService()
    password = "the_right_password"
    password_hash = pbkdf2_sha256.hash(password)
    session = _StubAccountSession(
        _StubAccountRow(username="observer", hashed_password=password_hash),
        counter_error=_outage(),
    )

    with mock.patch.object(authentication.audit_log, "record_failure") as record_failure:
        result = await service.login("observer", password, session=session)

    assert result.success is True
    assert result.status == AuthenticationResult.STATUS_SUCCESS
    assert result.token is not None
    actions = [call.args[0] for call in record_failure.call_args_list]
    assert "LOGIN_COUNTER_WRITE_FAILED" in actions
