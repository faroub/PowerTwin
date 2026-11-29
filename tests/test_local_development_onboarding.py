"""Tests for the local development onboarding path.

A local operator has to be able to start the platform, log into it and see the
plant it simulates. The properties these tests state are:

* the password the operator supplies through the ignored ``.env`` file opens
  the three local-only accounts, and it is the only password that does,
* the supplied password never reaches a log,
* a production deployment never consults the local accounts at all,
* the plant is built from the configured topology path, and an **illustrative**
  plant is refused in production.

The last property is the boundary that keeps the reference plant a simulation
reference: its parameters were never validated against a manufacturer document,
so it must never be able to stand in for the configuration of a real
deployment.
"""

from __future__ import annotations

import logging
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.core import auth_development
from backend.app.core.authentication import AuthenticationResult, AuthenticationService
from backend.app.core.config import settings
from backend.app.core.limits import AuthenticationRateLimiter
from backend.app.main import app
from backend.app.simulation.application import close_simulation, init_simulation

#: The reference plant that the local stack starts from.
REFERENCE_CONFIG = "configs/reference_10mw_20mwh.yaml"

#: The password an operator supplies through the ignored `.env` file. It is a
#: fixed test value and not a credential of anything.
LOCAL_PASSWORD = "local-onboarding-test-password"


@pytest.fixture
def operator_password(monkeypatch: pytest.MonkeyPatch) -> str:
    """Supply the development password the way an operator does: from the environment."""
    monkeypatch.setenv("POWERTWIN_DEV_PASSWORD", LOCAL_PASSWORD)
    return LOCAL_PASSWORD


@pytest.fixture
def isolated_auth_service(monkeypatch: pytest.MonkeyPatch) -> AuthenticationService:
    """Give the login route its own throttle, so the tests do not share one.

    The route holds a single service for the life of the process, and its
    throttle counts every attempt of every test that ran before. A service of
    its own keeps the assertions of these tests about the credentials rather
    than about the order the suite happened to run in.
    """
    service = AuthenticationService(AuthenticationRateLimiter(max_attempts=5, lockout_seconds=60))
    monkeypatch.setattr("backend.app.api.v1.auth._auth_service", service)
    return service


@pytest.fixture
def local_app() -> Any:
    """Provide an application that owns its own simulation runtime."""
    application = FastAPI()
    yield application
    close_simulation(application)


def _login(client: TestClient, password: str, username: str = "observer") -> str:
    """Log in and return the access token."""
    response = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert response.status_code == 200, response.text
    return str(response.json()["access_token"])


# =============================================================================
# The operator-supplied password opens the local accounts
# =============================================================================


def test_the_operator_supplied_password_opens_every_local_account(
    operator_password: str,
    isolated_auth_service: AuthenticationService,
) -> None:
    """The password from the `.env` file logs every local account in."""
    with TestClient(app) as client:
        for username in ("observer", "engineer", "admin"):
            response = client.post(
                "/api/v1/auth/login",
                json={"username": username, "password": operator_password},
            )

            assert response.status_code == 200, response.text
            body = response.json()
            assert body["username"] == username
            assert body["token_type"] == "bearer"
            assert body["access_token"]


def test_a_wrong_password_is_rejected(
    operator_password: str,
    isolated_auth_service: AuthenticationService,
) -> None:
    """The supplied password is the only one that opens a local account."""
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/auth/login",
            json={"username": "observer", "password": "not-the-operator-password"},
        )

    assert response.status_code == 401
    assert response.json()["detail"] == "Incorrect username or password."


def test_the_supplied_password_is_never_logged(
    operator_password: str,
    isolated_auth_service: AuthenticationService,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The secret never reaches the log, neither on a success nor on a refusal."""
    with caplog.at_level(logging.DEBUG):
        with TestClient(app) as client:
            client.post(
                "/api/v1/auth/login",
                json={"username": "observer", "password": "a-wrong-password"},
            )
            client.post(
                "/api/v1/auth/login",
                json={"username": "observer", "password": operator_password},
            )

    assert operator_password not in caplog.text


def test_the_password_from_the_ignored_file_reaches_a_host_run_backend(
    monkeypatch: pytest.MonkeyPatch,
    isolated_auth_service: AuthenticationService,
) -> None:
    """A backend started on the host reads the value from its configuration file.

    The Compose path hands the value over as an environment variable. A
    backend started directly on the host reads the same ignored `.env` file
    through its settings, so the operator does not have to export the secret
    a second way for the second way of running the platform.
    """
    monkeypatch.delenv("POWERTWIN_DEV_PASSWORD", raising=False)
    monkeypatch.setattr(settings, "POWERTWIN_DEV_PASSWORD", LOCAL_PASSWORD)

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/auth/login",
            json={"username": "observer", "password": LOCAL_PASSWORD},
        )

    assert response.status_code == 200, response.text


def test_an_unset_password_yields_a_random_one_that_is_not_logged(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Without an operator-supplied value the password is random and redacted."""
    monkeypatch.delenv("POWERTWIN_DEV_PASSWORD", raising=False)
    monkeypatch.delenv("POWERTWIN_DEFAULT_DEV_PASSWORD", raising=False)
    monkeypatch.setattr(settings, "POWERTWIN_DEV_PASSWORD", "")
    monkeypatch.setattr(auth_development, "_generated_dev_password", None)

    with caplog.at_level(logging.WARNING):
        passwords = auth_development.dev_user_passwords()

    assert len(set(passwords.values())) == 1
    assert passwords["admin"]
    assert "using a random default development password" in caplog.text
    assert passwords["admin"] not in caplog.text


# =============================================================================
# Production identity behaviour is unchanged
# =============================================================================


@pytest.mark.asyncio
async def test_a_production_deployment_never_consults_the_local_accounts(
    operator_password: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Production identities come from the database alone."""
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")

    service = AuthenticationService()

    assert service.dev_accounts == {}
    result = await service.login(
        "observer", operator_password, session=None, client_id="test-client"
    )
    assert result.success is False
    assert result.status == AuthenticationResult.STATUS_INVALID_CREDENTIALS


def test_a_production_process_reports_that_it_ignores_the_development_password(
    operator_password: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The operator is told that the value has no effect, without the value."""
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")

    with caplog.at_level(logging.WARNING):
        auth_development.warn_if_dev_password_ignored_in_production()

    assert "ignored" in caplog.text
    assert operator_password not in caplog.text


# =============================================================================
# The topology the simulation starts from
# =============================================================================


def test_the_plant_is_built_from_the_configured_topology_path(
    monkeypatch: pytest.MonkeyPatch,
    local_app: Any,
) -> None:
    """The configured path is the plant the simulation actually runs."""
    monkeypatch.setattr(settings, "TOPOLOGY_CONFIG_PATH", REFERENCE_CONFIG)

    status = init_simulation(local_app)

    assert status["plant_configured"] is True
    assert status["plant_topic"] == "REF_PLANT_10MW_20MWH"


def test_an_illustrative_plant_is_refused_in_production(
    monkeypatch: pytest.MonkeyPatch,
    local_app: Any,
) -> None:
    """The reference plant must never stand in for a real deployment's plant."""
    monkeypatch.setattr(settings, "TOPOLOGY_CONFIG_PATH", REFERENCE_CONFIG)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")

    status = init_simulation(local_app)

    assert status["plant_configured"] is False
    assert "illustrative" in status["message"]


def test_a_missing_topology_file_is_reported_and_starts_without_a_plant(
    monkeypatch: pytest.MonkeyPatch,
    local_app: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A configuration mistake is named, and the platform still comes up."""
    monkeypatch.setattr(settings, "TOPOLOGY_CONFIG_PATH", "configs/no-such-topology.yaml")

    with caplog.at_level(logging.ERROR):
        status = init_simulation(local_app)

    assert status["plant_configured"] is False
    assert "no-such-topology.yaml" in status["message"]
    assert "could not be read" in caplog.text


def test_no_topology_path_starts_without_a_plant(
    monkeypatch: pytest.MonkeyPatch,
    local_app: Any,
) -> None:
    """An unset path is the ordinary state of a deployment with no plant."""
    monkeypatch.setattr(settings, "TOPOLOGY_CONFIG_PATH", None)

    status = init_simulation(local_app)

    assert status["plant_configured"] is False
    assert status["engine_state"] == "NOT_CONNECTED"


def test_the_topology_endpoint_reports_the_reference_plant(
    operator_password: str,
    isolated_auth_service: AuthenticationService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The HMI reads the plant that the configured path produced."""
    monkeypatch.setattr(settings, "TOPOLOGY_CONFIG_PATH", REFERENCE_CONFIG)

    with TestClient(app) as client:
        token = _login(client, operator_password)
        response = client.get(
            "/api/v1/topology",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["plant_configured"] is True
    assert body["plant_id"] == "REF_PLANT_10MW_20MWH"
    assert body["illustrative"] is True
    assert body["counts"]["BATTERY_SYSTEM"] == 4
