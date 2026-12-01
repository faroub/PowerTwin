"""Automated Test Suite for Industrial HMI Workflows and Simulation Control API."""

import asyncio
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request
from starlette.responses import Response

from backend.app.api.v1.simulation_ctrl import (
    SimulationActionEnum,
    SimulationControlRequest,
    SimulationControlResponse,
    dispatch_simulation_control,
)
from backend.app.core.audit_sequence import (
    AuditPhase,
    AuditState,
    OperatorActionSequence,
)
from backend.app.simulation.runtime import get_simulation_runtime
from backend.app.topology.factory import PlantTopologyFactory


def test_unauthenticated_requests_rejected(client: TestClient) -> None:
    """Test unauthenticated requests to protected endpoints return 401 Unauthorized."""
    res_overview = client.get("/api/v1/overview")
    assert res_overview.status_code == 401

    res_control = client.post("/api/v1/simulation/control", json={"action": "PAUSE"})
    assert res_control.status_code == 401


def test_observer_role_can_read_telemetry_but_cannot_modify_simulation(
    client: TestClient,
    dev_test_password: str,
) -> None:
    """Test OBSERVER role can read overview SCADA metrics but is denied
    simulation control actions."""
    factory = PlantTopologyFactory()
    plant = factory.build_plant(factory.load_config_from_yaml("configs/reference_10mw_20mwh.yaml"))
    get_simulation_runtime(app=client.app).attach_plant(plant)

    login_res = client.post(
        "/api/v1/auth/login",
        json={"username": "observer", "password": dev_test_password},
    )
    assert login_res.status_code == 200
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    overview_res = client.get("/api/v1/overview", headers=headers)
    assert overview_res.status_code == 200
    assert overview_res.json()["simulation_state"] == "STOPPED"
    assert overview_res.json()["total_energy_mwh"] == 20.0

    control_res = client.post(
        "/api/v1/simulation/control", json={"action": "PAUSE"}, headers=headers
    )
    assert control_res.status_code == 403
    assert "Access denied" in control_res.json()["detail"]

    get_simulation_runtime(app=client.app).drop()


def test_simulation_control_returns_503_when_no_engine_connected(
    client: TestClient,
    dev_test_password: str,
) -> None:
    """Test simulation control API returns 503 NOT_CONNECTED when no active engine is attached."""
    get_simulation_runtime(app=client.app).drop()

    login_res = client.post(
        "/api/v1/auth/login",
        json={"username": "engineer", "password": dev_test_password},
    )
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    res = client.post("/api/v1/simulation/control", json={"action": "PAUSE"}, headers=headers)
    assert res.status_code == 503
    data = res.json()["detail"]
    assert data["status"] == "NOT_CONNECTED"


def test_simulation_control_executes_action_on_active_engine(
    client: TestClient,
    dev_test_password: str,
) -> None:
    """Test simulation control API executes action on active
    SimulationRunManager engine instance."""
    factory = PlantTopologyFactory()
    plant = factory.build_plant(factory.load_config_from_yaml("configs/reference_10mw_20mwh.yaml"))
    get_simulation_runtime(app=client.app).attach_plant(plant)

    login_res = client.post(
        "/api/v1/auth/login",
        json={"username": "engineer", "password": dev_test_password},
    )
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Execute START action
    res_start = client.post("/api/v1/simulation/control", json={"action": "START"}, headers=headers)
    assert res_start.status_code == 200
    data_start = res_start.json()
    assert data_start["status"] == "SUCCESS"
    assert data_start["engine_state"] == "RUNNING"

    # Execute PAUSE action
    res_pause = client.post("/api/v1/simulation/control", json={"action": "PAUSE"}, headers=headers)
    assert res_pause.status_code == 200
    data_pause = res_pause.json()
    assert data_pause["status"] == "SUCCESS"
    assert data_pause["engine_state"] == "PAUSED"

    get_simulation_runtime(app=client.app).drop()


def test_simulation_control_rejects_unknown_action(
    client: TestClient,
    dev_test_password: str,
) -> None:
    """Test simulation control API rejects unknown/invalid action string with 422."""
    login_res = client.post(
        "/api/v1/auth/login",
        json={"username": "engineer", "password": dev_test_password},
    )
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    res = client.post(
        "/api/v1/simulation/control",
        json={"action": "UNKNOWN_ACTION_STRING"},
        headers=headers,
    )
    assert res.status_code == 422


def test_simulation_control_audits_unexpected_runtime_failures(
    client: TestClient,
    dev_test_password: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unexpected execution errors still produce a failed audit result."""
    factory = PlantTopologyFactory()
    plant = factory.build_plant(factory.load_config_from_yaml("configs/reference_10mw_20mwh.yaml"))
    runtime = get_simulation_runtime(app=client.app)
    runtime.attach_plant(plant)

    def fail_start() -> None:
        raise RuntimeError("controlled runtime failure")

    monkeypatch.setattr(runtime, "start", fail_start)
    login_res = client.post(
        "/api/v1/auth/login",
        json={"username": "engineer", "password": dev_test_password},
    )
    headers = {"Authorization": f"Bearer {login_res.json()['access_token']}"}

    response = client.post(
        "/api/v1/simulation/control",
        json={"action": "START"},
        headers=headers,
    )

    assert response.status_code == 500
    detail = response.json()["detail"]
    assert detail["status"] == "EXECUTION_FAILED"
    assert detail["audit"]["status"] == "RECORDED"
    assert detail["audit"]["phase"] == "RESULT"
    assert detail["audit"]["action_executed"] is True
    runtime.drop()


@pytest.mark.asyncio
async def test_simulation_control_step_does_not_block_the_async_event_loop(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A bounded STEP executes in a worker while the request event loop stays responsive."""
    factory = PlantTopologyFactory()
    plant = factory.build_plant(factory.load_config_from_yaml("configs/reference_10mw_20mwh.yaml"))
    runtime = get_simulation_runtime(app=client.app)
    runtime.attach_plant(plant)

    step_entered = threading.Event()
    step_release = threading.Event()
    timer = threading.Timer(0.25, step_release.set)
    original_step = runtime.step

    def gated_step(num_steps: int) -> list[str]:
        step_entered.set()
        if not step_release.wait(timeout=1.0):
            raise TimeoutError("test did not release simulation STEP")
        return original_step(num_steps)

    monkeypatch.setattr(runtime, "step", gated_step)
    request = Request(
        {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "server": ("testserver", 80),
            "client": ("testclient", 123),
            "root_path": "",
            "path": "/api/v1/simulation/control",
            "raw_path": b"/api/v1/simulation/control",
            "query_string": b"",
            "headers": [],
            "app": client.app,
        }
    )
    timestamps: dict[str, float] = {}

    async def pulse() -> None:
        await asyncio.sleep(0.02)
        timestamps["pulse"] = time.monotonic()

    async def control() -> SimulationControlResponse:
        result = await dispatch_simulation_control(
            SimulationControlRequest(action=SimulationActionEnum.STEP, steps=1),
            request,
            Response(),
            _user=SimpleNamespace(username="engineer"),
        )
        timestamps["control"] = time.monotonic()
        return result

    timer.start()
    try:
        pulse_task = asyncio.create_task(pulse())
        control_task = asyncio.create_task(control())
        assert await asyncio.wait_for(asyncio.to_thread(step_entered.wait), timeout=1.0)
        result, _ = await asyncio.wait_for(
            asyncio.gather(control_task, pulse_task),
            timeout=1.5,
        )
        assert result.status == "SUCCESS"
        assert timestamps["pulse"] < timestamps["control"]
    finally:
        step_release.set()
        timer.cancel()
        runtime.drop()


@pytest.mark.asyncio
async def test_cancelled_simulation_control_still_records_the_worker_outcome(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Request cancellation waits for the worker and records its final outcome."""
    factory = PlantTopologyFactory()
    plant = factory.build_plant(factory.load_config_from_yaml("configs/reference_10mw_20mwh.yaml"))
    runtime = get_simulation_runtime(app=client.app)
    runtime.attach_plant(plant)

    step_entered = threading.Event()
    step_release = threading.Event()
    original_step = runtime.step
    recorded_results: list[AuditState] = []
    original_record_result = OperatorActionSequence.record_result

    def gated_step(num_steps: int) -> list[str]:
        step_entered.set()
        if not step_release.wait(timeout=1.0):
            raise TimeoutError("test did not release simulation STEP")
        return original_step(num_steps)

    def capture_result(
        sequence: OperatorActionSequence,
        *,
        outcome: str,
        reason: str,
        phase: AuditPhase = AuditPhase.RESULT,
        details: dict[str, Any] | None = None,
    ) -> AuditState:
        result = original_record_result(
            sequence,
            outcome=outcome,
            reason=reason,
            phase=phase,
            details=details,
        )
        recorded_results.append(result)
        return result

    monkeypatch.setattr(runtime, "step", gated_step)
    monkeypatch.setattr(OperatorActionSequence, "record_result", capture_result)
    request = Request(
        {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "server": ("testserver", 80),
            "client": ("testclient", 123),
            "root_path": "",
            "path": "/api/v1/simulation/control",
            "raw_path": b"/api/v1/simulation/control",
            "query_string": b"",
            "headers": [],
            "app": client.app,
        }
    )
    control_task = asyncio.create_task(
        dispatch_simulation_control(
            SimulationControlRequest(action=SimulationActionEnum.STEP, steps=1),
            request,
            Response(),
            _user=SimpleNamespace(username="engineer"),
        )
    )
    try:
        assert await asyncio.wait_for(asyncio.to_thread(step_entered.wait), timeout=1.0)
        control_task.cancel()
        step_release.set()
        with pytest.raises(asyncio.CancelledError):
            await control_task

        assert len(recorded_results) == 1
        assert recorded_results[0].phase is AuditPhase.RESULT
        assert recorded_results[0].action_executed is True
    finally:
        step_release.set()
        if not control_task.done():
            control_task.cancel()
        await asyncio.gather(control_task, return_exceptions=True)
        runtime.drop()
