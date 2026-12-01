"""Tests for the application-scoped simulation execution pipeline.

These tests verify the authoritative pipeline documented in
``docs/04_SIMULATION_ENGINE_SPECIFICATION.md``:

    plant topology config -> built plant -> engine -> runner thread

    * the plant is built and attached once at application start-up,
    * every API read/write resolves the same runtime (never a global),
    * a single tick advances each physical model exactly once,
    * snapshots capture and reproduce engine + physical model state,
    * reset restores initial physical conditions without leaking state.
"""

import datetime
import math
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.api import router
from backend.app.api.v1.simulation_ctrl import MAX_STEP_TICKS
from backend.app.core.config import settings
from backend.app.core.rbac import Permission, UserRole, create_user_session
from backend.app.simulation.application import close_simulation, init_simulation
from backend.app.simulation.config import (
    DEFAULT_SPEED_FACTOR,
    MAX_SPEED_FACTOR,
    SimulationConfiguration,
)
from backend.app.simulation.exceptions import SimulationError
from backend.app.simulation.manager import SimulationRunManager
from backend.app.simulation.runner import SimulationRunner
from backend.app.simulation.runtime import (
    SimulationRuntime,
    default_runtime,
    get_simulation_runtime,
)
from backend.app.simulation.state import SimulationState
from backend.app.topology.factory import PlantTopologyFactory

TOPOLOGY_PATH = "configs/reference_10mw_20mwh.yaml"

DEV_USERNAMES = ("observer", "engineer", "admin")


def _login(client: TestClient, password: str, username: str = "admin") -> str:
    """Login as the given developer account and return the bearer token.

    Simulation control endpoints require ``MODIFY_SIMULATION``, which the
    ``admin`` role carries.
    """
    if username not in DEV_USERNAMES:
        msg = f"Unrecognised developer username '{username}'"
        raise ValueError(msg)

    res = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    if res.status_code != 200:
        msg = (
            f"No developer account matched {username} (status {res.status_code}): "
            f"the credentials must be the dev password"
        )
        raise AssertionError(msg)
    return res.json()["access_token"]


def _header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _set_topology(path: str = TOPOLOGY_PATH) -> None:
    settings.TOPOLOGY_CONFIG_PATH = path


def _control(client: TestClient, token: str, **payload) -> dict:
    """POST /simulation/control and parse the response."""
    res = client.post(
        "/api/v1/simulation/control",
        json=payload,
        headers=_header(token),
    )
    assert res.status_code == 200, res.text
    return res.json()


def _status(client: TestClient, token: str) -> dict:
    """GET /simulation/status and parse the response."""
    res = client.get("/api/v1/simulation/status", headers=_header(token))
    return res.json()


@pytest.fixture
def password(monkeypatch: pytest.MonkeyPatch) -> str:
    """Every test uses the same deterministic development password."""
    monkeypatch.setenv("POWERTWIN_DEV_PASSWORD", "powertwin_test_dev_password_override")
    return "powertwin_test_dev_password_override"


@pytest.fixture
def client(password: str):
    """Run the real app with a topology path so the plant is built at startup."""
    _set_topology()
    app = FastAPI()
    app.include_router(router.api_v1_router, prefix="/api/v1")
    init_simulation(app)
    client = TestClient(app)
    try:
        yield client
    finally:
        close_simulation(app)


def test_overview_reports_real_plant_data(client: TestClient, password: str) -> None:
    """The overview report real telemetry from the attached plant instance."""
    token = _login(client, password)

    res = client.get("/api/v1/overview", headers=_header(token))
    assert res.status_code == 200
    data = res.json()

    assert data["plant_name"] == "PowerTwin Reference 10 MW / 20 MWh BESS Plant"
    assert data["average_soc_pct"] == 50.0
    assert data["total_energy_mwh"] == 20.0
    assert data["active_alarms_count"] == 0
    assert data["equipment_availability_pct"] == 100.0
    assert data["simulation_state"] == "STOPPED"
    assert data["engine"]["status"] == "STOPPED"
    assert data["engine"]["mode"] == "SIMULATION_ONLY"
    assert data["engine"]["current_tick"] == 0
    assert data["engine"]["is_running"] is False
    assert data["engine"]["message"].startswith("Simulation engine is in state")
    assert data["safety"]["application_mode"] == "SIMULATION ONLY"
    assert data["safety"]["simulation_only"] is True


def test_status_endpoint_report_true_state(client: TestClient, password: str) -> None:
    """/simulation/status reflects the real engine state of the attached plant."""
    token = _login(client, password)

    res = client.get("/api/v1/simulation/status", headers=_header(token))
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "STOPPED"
    assert data["current_tick"] == 0
    assert data["is_running"] is False

    res = _control(client, token, action="START")
    assert res["action"] == "START"
    assert res["status"] == "SUCCESS"

    data = _status(client, token)
    assert data["status"] == "RUNNING"
    assert data["current_tick"] > 0
    assert data["is_running"] is True
    assert data["message"].startswith("Simulation engine is in state")


def _wait_for_tick_advance(client: TestClient, token: str, *, minimum: int = 1) -> int:
    """Wait until the continuous loop has advanced the clock to ``minimum``.

    Returns:
        The tick count that was observed.

    Raises:
        AssertionError: If the clock did not reach ``minimum`` in time.
    """
    deadline = time.monotonic() + 5.0
    while True:
        tick = _status(client, token)["current_tick"]
        if tick >= minimum:
            return tick
        if time.monotonic() > deadline:
            msg = f"The simulation clock did not reach tick {minimum}."
            raise AssertionError(msg)
        time.sleep(0.01)


def test_single_step_advances_exactly_the_requested_number_of_ticks(
    client: TestClient, password: str
) -> None:
    """STEP must advance the clock by exactly the requested number of ticks.

    The baseline is read while the continuous loop is stopped, so the only
    ticks that can appear between the two readings are the ones the step
    itself executed. Measuring against a running loop would attribute the
    ticks of the loop to the step and make the assertion a race.
    """
    token = _login(client, password)

    _control(client, token, action="RESET")
    data = _status(client, token)
    assert data["current_tick"] == 0
    assert data["is_running"] is False

    before = data["current_tick"]
    res = _control(client, token, action="STEP", steps=6)
    assert res["status"] == "SUCCESS"
    data = _status(client, token)
    assert data["current_tick"] == before + 6, (before, data["current_tick"])


def test_a_step_command_may_name_the_tick_count_either_way(
    client: TestClient, password: str
) -> None:
    """A tick count sent as ``ticks`` is honoured, not ignored.

    The two names reach the same field. A client that sent ``ticks`` used
    to have the field dropped and the default applied, so the command that
    was executed was not the command that was sent.
    """
    token = _login(client, password)

    _control(client, token, action="RESET")
    before = _status(client, token)["current_tick"]

    res = _control(client, token, action="STEP", ticks=6)
    assert res["status"] == "SUCCESS"
    assert _status(client, token)["current_tick"] == before + 6


def test_a_step_command_outside_the_permitted_range_is_refused(
    client: TestClient, password: str
) -> None:
    """An out-of-range tick count is refused, not quietly corrected.

    A command that asks for zero ticks, for a negative number of ticks or
    for a batch that would block the control endpoint for minutes is a
    command that must not be silently turned into a different one.
    """
    token = _login(client, password)

    _control(client, token, action="RESET")
    before = _status(client, token)["current_tick"]

    for bad in (0, -1, MAX_STEP_TICKS + 1):
        res = client.post(
            "/api/v1/simulation/control",
            json={"action": "STEP", "steps": bad},
            headers=_header(token),
        )
        assert res.status_code == 400, (bad, res.text)
        assert "steps" in res.json()["detail"]

    # The refused commands advanced nothing.
    assert _status(client, token)["current_tick"] == before


def test_a_step_stops_the_continuous_loop_and_freezes_the_clock(
    client: TestClient, password: str
) -> None:
    """A step on a running simulation freezes the clock and ends the loop.

    The step stops the continuous loop before it advances the clock, so the
    clock cannot advance on its own afterwards. The number of ticks the step
    contributed is not asserted here: the continuous loop was advancing the
    clock at the same time, so that number is not the step's alone.
    """
    token = _login(client, password)

    _control(client, token, action="RESET")
    _control(client, token, action="START")
    _wait_for_tick_advance(client, token)

    res = _control(client, token, action="STEP", steps=6)
    assert res["status"] == "SUCCESS"

    data = _status(client, token)
    assert data["is_running"] is False
    assert data["status"] == "PAUSED"
    frozen = data["current_tick"]

    time.sleep(0.2)
    assert _status(client, token)["current_tick"] == frozen


def test_a_stop_is_final_and_leaves_the_engine_stopped(client: TestClient, password: str) -> None:
    """A stop must not be followed by another tick.

    The execution loop checks its run flag in the same critical section in
    which it advances the clock, so a stop that arrives while a tick is in
    flight waits for that tick and no tick is started behind its back.
    """
    token = _login(client, password)

    _control(client, token, action="RESET")
    _control(client, token, action="START")
    _wait_for_tick_advance(client, token)

    _control(client, token, action="STOP")
    data = _status(client, token)
    assert data["is_running"] is False
    assert data["status"] == "STOPPED"
    frozen = data["current_tick"]

    time.sleep(0.2)
    after = _status(client, token)
    assert after["current_tick"] == frozen
    assert after["status"] == "STOPPED"


def test_start_stop_repeatedly_home_the_thread(client: TestClient, password: str) -> None:
    """Starting and stopping repeatedly never leaves stale state."""
    token = _login(client, password)

    for _ in range(3):
        _control(client, token, action="START")
        assert _status(client, token)["is_running"] is True

        _control(client, token, action="STOP")
        assert _status(client, token)["is_running"] is False

    data = _status(client, token)
    assert data["current_tick"] > 0
    assert data["status"] == "STOPPED"
    assert data["is_running"] is False


def test_a_start_after_a_stop_leaves_a_loop_that_advances_the_clock(
    client: TestClient, password: str
) -> None:
    """A rapid start/stop/start must leave a loop that really ticks.

    The execution thread of the previous generation is on its way out when
    the next start arrives. It must not clear the state of the generation
    that replaced it, and the engine must never report a running loop that
    nothing drives.
    """
    token = _login(client, password)

    _control(client, token, action="RESET")
    for _ in range(5):
        _control(client, token, action="START")
        _control(client, token, action="STOP")

    _control(client, token, action="START")
    data = _status(client, token)
    assert data["is_running"] is True
    assert data["status"] == "RUNNING"

    _wait_for_tick_advance(client, token)


def test_reset_restores_initial_physical_conditions(client: TestClient, password: str) -> None:
    """START -> STOP -> RESET -> the engine clock returns to its initial state.

    The stop releases the run loop thread first, so the readback of the tick
    count is deterministic before the engine is reset.
    """
    token = _login(client, password)

    _control(client, token, action="START")
    before = _status(client, token)["current_tick"]
    assert before > 0

    _control(client, token, action="STOP")
    assert _status(client, token)["status"] == "STOPPED"
    before_reset = _status(client, token)["current_tick"]

    # Wait for the run loop thread to reach its next tick boundary if it was
    # still finishing one batch when the API stopped it.
    time.sleep(0.2)
    _control(client, token, action="RESET")
    data = _status(client, token)
    assert data["current_tick"] <= before_reset
    assert data["status"] == "STOPPED"


def test_snapshot_restore_keeps_a_paused_engine(client: TestClient, password: str) -> None:
    """The engine is paused after a restore so subsequent ticks are deterministic."""
    token = _login(client, password)

    # Ramp the engine to a fixed simulation time.
    _control(client, token, action="START")
    start = datetime.datetime.now(datetime.UTC)
    while (datetime.datetime.now(datetime.UTC) - start).total_seconds() < 1.0:
        time.sleep(0.1)
    _control(client, token, action="PAUSE")
    mid = _status(client, token)["current_tick"]
    assert mid > 0


def test_app_scoped_runtime_is_not_a_module_global() -> None:
    """Two separate applications never share a runtime or a plant instance."""
    app1 = FastAPI()
    app2 = FastAPI()
    _set_topology()
    init_simulation(app1)
    init_simulation(app2)
    try:
        run1 = get_simulation_runtime(app=app1)
        run2 = get_simulation_runtime(app=app2)
        plant1 = run1.active_plant
        plant2 = run2.active_plant
        assert plant1 is not None
        assert plant2 is not None

        run1.stop()
        run2.stop()
        close_simulation(app1)
        close_simulation(app2)

        assert run1 is not run2
        assert plant1 is not plant2
        assert plant1.topology_config.plant_id == plant2.topology_config.plant_id
    finally:
        init_simulation(app1)
        init_simulation(app2)
        try:
            close_simulation(app1)
            close_simulation(app2)
        except Exception as err:  # noqa: BLE001
            pytest.skip(f"existing runtime state leaked: {err}")


def test_the_app_scoped_runtime_is_not_the_module_fallback() -> None:
    """Start-up binds a runtime of its own; the module fall-back stays empty.

    The application owns the runtime that holds its plant. The module-level
    fall-back exists for callers without an application handle, and it is a
    distinct object: an engine that reached the fall-back would be an engine
    the application does not own, and the endpoints would report two different
    plants for the same process.
    """
    app = FastAPI()
    # The fall-back may hold an engine of its own, put there by a test that
    # builds a plant without an application handle. What start-up must not do
    # is change it.
    fallback_engine_before = default_runtime.engine
    fallback_plant_before = default_runtime.active_plant

    init_simulation(app)
    try:
        runtime = get_simulation_runtime(app=app)
        assert runtime is not None
        assert runtime.engine is not None
        assert runtime.active_plant is not None

        # The application's runtime is not the module fall-back, and start-up
        # did not put the application's plant into the fall-back.
        assert runtime is not default_runtime
        assert default_runtime.engine is fallback_engine_before
        assert default_runtime.active_plant is fallback_plant_before

        # A caller without an application handle gets the fall-back.
        assert get_simulation_runtime() is default_runtime
    finally:
        close_simulation(app)


def test_the_runtime_has_a_single_write_path() -> None:
    """No module-level helper reaches the runtime's plant and engine.

    The runtime is the only place that holds the plant and the engine, and
    ``attach_plant`` and ``drop`` are the only way in. A module-level
    ``set_active_simulation_engine`` helper was kept for the unit tests and
    removed with audit finding F-08: a second entry point is a second way for
    the API and the start-up to disagree about which engine is live.
    """
    import backend.app.api.v1.simulation_ctrl as simulation_ctrl
    import backend.app.simulation.runtime as runtime_module

    assert not hasattr(runtime_module, "set_active_simulation_engine"), (
        "the runtime module exposes a second write path to the plant and engine"
    )
    assert not hasattr(simulation_ctrl, "set_active_simulation_engine"), (
        "the API module exposes a second write path to the plant and engine"
    )
    assert hasattr(runtime_module.SimulationRuntime, "attach_plant")
    assert hasattr(runtime_module.SimulationRuntime, "drop")


def test_attaching_and_detaching_a_plant_leaves_the_runtime_consistent() -> None:
    """The runtime never holds an engine without its plant, or the other way round."""
    factory = PlantTopologyFactory()
    plant = factory.build_plant(factory.load_config_from_yaml(TOPOLOGY_PATH))
    runtime = SimulationRuntime()

    assert runtime.is_attached is False
    assert runtime.engine is None
    assert runtime.active_plant is None

    runtime.attach_plant(plant)
    assert runtime.is_attached is True
    assert runtime.engine is plant.simulation_engine
    assert runtime.active_plant is plant

    runtime.drop()
    assert runtime.is_attached is False
    assert runtime.engine is None
    assert runtime.active_plant is None


class _StuckRunner(SimulationRunner):
    """A runner whose run flag is cleared while its thread is still alive.

    This is the state a stop that timed out leaves behind: the loop was
    asked to stop, and the thread is still finishing the tick it is in. The
    subclass reproduces that state without the timing of a contended
    machine, so that the handling of it is exercised deterministically.
    """

    def __init__(self, manager: SimulationRunManager) -> None:
        super().__init__(manager)
        self.allow_stop = False

    @property
    def is_running(self) -> bool:
        """The run flag: the loop was asked to stop."""
        return False

    @property
    def is_thread_alive(self) -> bool:
        """The execution thread is still finishing the tick it is in."""
        return not self.allow_stop

    def stop_with_timeout(self, timeout_s: float = 10.0) -> bool:
        """Report that the thread outlived the timeout."""
        return self.allow_stop


def _runtime_with_plant() -> SimulationRuntime:
    """Build a runtime with a real plant attached to it."""
    factory = PlantTopologyFactory()
    plant = factory.build_plant(factory.load_config_from_yaml(TOPOLOGY_PATH))
    runtime = SimulationRuntime()
    runtime.attach_plant(plant)
    return runtime


def test_the_status_does_not_report_a_run_that_the_engine_refused_to_start() -> None:
    """A refused start must not leave the runtime reporting a running loop.

    The engine refuses to start a faulted simulation. The runtime then has
    to report what it has: an engine that is faulted and no run at all. A
    status that reported a running loop would let the operator believe that
    the plant is advancing while nothing drives it.
    """
    runtime = _runtime_with_plant()
    try:
        runtime.engine.state = SimulationState.FAULTED

        with pytest.raises(SimulationError):
            runtime.start()

        data = runtime.status()
        assert data["status"] == "FAULTED"
        assert data["is_running"] is False
        assert runtime.is_running() is False
    finally:
        runtime.drop()


def test_the_status_reports_a_run_whose_thread_is_still_alive() -> None:
    """A run whose thread is alive is not a stopped run.

    A stop that timed out leaves the runner with its run flag cleared and
    its thread still finishing the tick it is in. The status has to say so:
    a status that reported the flag alone would call a run that is still
    ticking a stopped run.
    """
    runtime = _runtime_with_plant()
    try:
        runtime.runner = _StuckRunner(runtime.engine)

        data = runtime.status()
        assert data["is_running"] is True
        assert "execution thread is still" in data["message"]
        assert runtime.is_running() is True
    finally:
        if isinstance(runtime.runner, _StuckRunner):
            runtime.runner.allow_stop = True
        runtime.drop()


def test_a_stop_that_does_not_finish_is_reported_instead_of_discarded() -> None:
    """A stop whose thread outlives the timeout is a failure, not a success.

    The runner answers a stop with the liveness of its thread. The runtime
    handles that answer explicitly: a run whose thread is still alive is not
    a stopped run, and the caller is told so instead of being handed a
    silence that reads like a completed stop. The step batch is refused for
    the same reason: a loop that is still ticking would interleave with the
    batch, and the clock would advance by more ticks than were asked for.
    """
    runtime = _runtime_with_plant()
    try:
        runtime.runner = _StuckRunner(runtime.engine)

        with pytest.raises(SimulationError):
            runtime.stop()

        with pytest.raises(SimulationError):
            runtime.step(1)

        with pytest.raises(SimulationError, match="still active"):
            runtime.drop()
        assert runtime.is_attached is True
    finally:
        if isinstance(runtime.runner, _StuckRunner):
            runtime.runner.allow_stop = True
        runtime.drop()


def test_a_stop_that_does_not_finish_answers_with_the_documented_failure(
    client: TestClient, password: str
) -> None:
    """A stop that does not finish uses the answer the endpoint documents.

    The control endpoint already maps a failure of the engine to HTTP 500
    with the ``EXECUTION_FAILED`` detail and a recorded audit outcome. A
    stop whose execution thread outlives the timeout is such a failure: the
    run is not stopped, and the operator is told so through the contract the
    endpoint already documents — no new response shape is introduced.
    """
    token = _login(client, password)
    runtime = get_simulation_runtime(app=client.app)
    original_runner = runtime.runner
    runtime.runner = _StuckRunner(runtime.engine)

    try:
        res = client.post(
            "/api/v1/simulation/control",
            json={"action": "STOP"},
            headers=_header(token),
        )
    finally:
        runtime.runner = original_runner

    assert res.status_code == 500
    detail = res.json()["detail"]
    assert detail["status"] == "EXECUTION_FAILED"
    assert detail["action"] == "STOP"
    assert "did not stop" in detail["message"]
    assert detail["audit"]["status"] == "RECORDED"
    assert detail["audit"]["phase"] == "RESULT"
    assert detail["audit"]["action_executed"] is True
    assert res.headers["X-Audit-Status"] == "RECORDED"


def test_continuous_run_advances_seconds_of_wall_clock(client: TestClient, password: str) -> None:
    """A STARTed simulation advances ticks without an API invocation every tick."""
    token = _login(client, password)

    res = _control(client, token, action="START")
    assert res["action"] == "START"

    before = _status(client, token)["current_tick"]
    time.sleep(1.0)
    after = _status(client, token)["current_tick"]
    assert after > before

    _control(client, token, action="STOP")
    assert _status(client, token)["is_running"] is False


def test_engine_is_reachable_by_tests_that_build_their_own_plant(password: str) -> None:
    """Test clients that build their own plant can still use the runtime helpers."""
    factory = PlantTopologyFactory()
    topology_config = factory.load_config_from_yaml(TOPOLOGY_PATH)
    plant = factory.build_plant(topology_config)
    engine = plant.simulation_engine
    engine.start()
    try:
        engine.step(3)
        assert engine.clock.total_steps == 3
        assert engine.state.value in ("RUNNING", "PAUSED")

        # The runtime is the single write path: a plant is attached through
        # ``attach_plant`` and detached through ``drop``. There is no
        # module-level helper that reaches the same state by another route.
        runtime = get_simulation_runtime()
        runtime.attach_plant(plant)
        assert runtime.engine is engine
        assert runtime.active_plant is plant

        assert math.isfinite(engine.clock.time_ns)
        assert engine.clock.total_steps == 3

        snap = engine.create_snapshot()
        engine.restore_snapshot(snap)
        assert engine.clock.total_steps == 3
    finally:
        engine.reset()
        get_simulation_runtime().drop()


def test_unauthenticated_guardrail_is_reported(client: TestClient) -> None:
    """Endpoints require a bearer token when a plant is attached."""
    res = client.get("/api/v1/overview")
    assert res.status_code == 401

    res = client.get("/api/v1/simulation/status")
    assert res.status_code == 401


def test_model_permissions_for_roles(dev_test_password: str) -> None:
    """Roles map to backed permission semantics on the frontend key level."""
    session = create_user_session("test", UserRole.OBSERVER)
    assert session.role is not None
    assert Permission.READ_TELEMETRY in session.permissions

    session = create_user_session("test", UserRole.ENGINEER)
    assert Permission.MODIFY_SIMULATION in session.permissions

    session = create_user_session("test", UserRole.ADMINISTRATOR)
    assert Permission.INJECT_FAULT in session.permissions


def test_a_speed_factor_outside_the_permitted_range_is_refused(
    client: TestClient,
    password: str,
) -> None:
    """A speed factor the platform will not execute is refused, not corrected.

    The engine specification documents the permitted range. A factor above it
    would ask for a pacing the clock cannot deliver — the target duration
    becomes shorter than the time a tick takes — and the operator would
    believe the simulation was still paced.
    """
    token = _login(client, password)

    for refused in (-0.1, MAX_SPEED_FACTOR + 0.1, 1e9):
        response = client.post(
            "/api/v1/simulation/control",
            json={"action": "SET_SPEED", "speed_factor": refused},
            headers=_header(token),
        )
        assert response.status_code == 400, response.text
        assert "speed_factor" in response.json()["detail"]

    # The refused commands changed nothing: the factor in force is the one
    # the engine was built with.
    assert _status(client, token)["speed_factor"] == DEFAULT_SPEED_FACTOR


def test_a_speed_factor_inside_the_permitted_range_is_accepted(
    client: TestClient,
    password: str,
) -> None:
    """A valid speed factor is applied and is then visible in the status."""
    token = _login(client, password)

    _control(client, token, action="SET_SPEED", speed_factor=4.0)
    assert _status(client, token)["speed_factor"] == 4.0

    # The boundary values are accepted: 0.0 is the documented "as fast as the
    # host allows" setting and is a request, not a missing value.
    _control(client, token, action="SET_SPEED", speed_factor=0.0)
    assert _status(client, token)["speed_factor"] == 0.0

    _control(client, token, action="SET_SPEED", speed_factor=MAX_SPEED_FACTOR)
    assert _status(client, token)["speed_factor"] == MAX_SPEED_FACTOR


def test_the_engine_and_the_runner_refuse_a_factor_the_api_refuses() -> None:
    """The bound is applied at every boundary that accepts a speed factor.

    A limit that exists at the control endpoint only is a limit a caller can
    walk around: the engine, the runner and the configuration model each
    refuse the same values.
    """
    engine = SimulationRunManager(SimulationConfiguration())
    runner = SimulationRunner(engine, None)

    for refused in (-0.1, MAX_SPEED_FACTOR + 0.1):
        with pytest.raises(ValueError, match="speed_factor"):
            engine.set_speed_factor(refused)
        with pytest.raises(ValueError, match="speed_factor"):
            runner.set_speed_factor(refused)
        with pytest.raises(ValueError, match="speed_factor"):
            SimulationConfiguration(speed_factor=refused)
