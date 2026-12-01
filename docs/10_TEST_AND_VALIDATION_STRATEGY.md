# PowerTwin — Test and Validation Strategy

## 1. Overview & Testing Levels

PowerTwin enforces a comprehensive testing strategy combining unit tests, integration tests, deterministic replay validation, and end-to-end HMI testing.

```
+-------------------------------------------------------------------------------+
|                       PLAYWRIGHT END-TO-END HMI TESTS                         |
|  - UI Workflows, Confirmation Modials, Telemetry Polling, Charting            |
+-------------------------------------------------------------------------------+
                                       |
                                       v
+-------------------------------------------------------------------------------+
|                      INTEGRATION & CIL EMULATOR TESTS                         |
|  - Multi-Component DAG Ticks, Modbus TCP Server Register Reads/Writes, DB    |
+-------------------------------------------------------------------------------+
                                       |
                                       v
+-------------------------------------------------------------------------------+
|                       PYTEST UNIT TESTS & PROPERTY-BASED TESTS                |
|  - Cell Math, Inverter Curves, Protection Limiters, Snapshot Determinism     |
+-------------------------------------------------------------------------------+
```

---

## 2. Testing Methodologies

### 2.1 Backend Unit Tests (`pytest`)
- Focuses on individual model equations, equivalent circuit calculations, Pydantic configuration schemas, and controller state machines.
- Target: $>85\%$ line coverage across all backend modules.

**Current state.** The suite is **996 tests in 48 files**, and the enforced
coverage policy (`scripts/check_coverage.py`) sets a per-domain floor of 80 %
lines / 60 % branches globally, with tighter floors on the battery, PCS,
controller, topology and plugin domains. The policy is enforced by the
pipeline, not by convention. `tests/test_illustrative_parameters.py` holds the
labelling of illustrative parameters (`AGENTS.md` §2.14): it asserts that both
shipped example configurations state the `illustrative` marker on the plant
and on every one of their items, that an unstated marker labels rather than
stays silent, that a plant claiming to be validated while one of its items is
illustrative is refused, and that the plant factory carries the marker into
the runtime equipment metadata.

### 2.2 Determinism & Numerical Stability Verification

What the platform actually verifies, and what it does not:

- **The clock is deterministic and the seed is honoured.**
  `tests/test_simulation_engine.py` asserts that the clock advances by exactly
  the step size, that an invalid step is refused, that pause, resume, step and
  reset behave as documented, and that a snapshot restores the physical
  equipment states and the deterministic RNG state together with the step
  counter.
- **The endurance campaign compares two runs of the same seed.**
  `scripts/endurance_campaign.py` runs the same number of ticks twice and
  compares a **fingerprint** of the resulting engine snapshot; a mismatch fails
  the campaign. The script's own default is 36 000 ticks; the nightly job
  invokes it explicitly with **360 000 ticks**, seed 42 and two repeats. The
  fingerprint is not a recorded expectation — it is derived from the state, so
  it proves that two runs of the same seed agree with each other, not that
  either matches a golden file. `tests/test_ci_scripts.py` covers the
  fingerprint itself (it ignores the non-deterministic fields, and it changes
  when the state changes).
- **Property-based tests bound the physics.**
  `tests/test_hypothesis_physics.py` uses Hypothesis to assert the PCS P/Q
  capability circle bound, battery SoC conservation, FCR droop proportionality
  and the transformer loss bound over generated inputs.
- **Non-finite inputs are refused rather than propagated.**
  The battery, PCS and control tests reject `NaN` and `Inf` inputs at the
  model boundary.

**What is not verified.** Two claims that earlier revisions of this document
made are **not true of this platform** and have been removed:

- *There is no golden telemetry baseline.* The repository contains **no**
  pre-recorded golden output files and no test compares a run against one. The
  determinism evidence is the snapshot fingerprint of the endurance campaign and
  the RNG-restoration assertions, not a recorded baseline.
- *There is no 100 000-tick golden-baseline test.* The longest automated run
  is the nightly endurance campaign's **360 000 ticks** — longer than the
  100 000 the earlier revision named — but it still compares two runs of the
  same seed against each other rather than against a recorded baseline, and it
  runs in the nightly job rather than in the per-commit suite.
- *There is no deterministic replay of a recorded run.* What exists is state
  **serialization and restore** (`snapshot.py`) and the **scenario** framework
  (`scenario.py`, `scenario_runner.py`), which runs a defined sequence of
  events against the plant. Re-executing a past run from a recording is not
  implemented.

### 2.3 Protocol Emulator & Ingress Validation Tests

**Modbus TCP is the only protocol implemented.** There is no DNP3 and no
SunSpec anywhere in the source.

- `tests/test_protocol_gateway_modbus_tcp.py` drives a real Modbus TCP client
  against the gateway over a socket: register reads and writes, the read-only
  telemetry registers, the command write registers, and the watchdog
  heartbeat.
- `tests/test_protocol_gateway.py` covers the gateway service itself: the
  semantic validation of a write, the audit trail of accepted and rejected
  commands, the routing into the plant, and the watchdog that places the
  plant in a defined safe state when the controller stops communicating.
- Out-of-range, stale and undecodable writes are rejected at the command
  boundary and recorded, rather than crashing the server.

### 2.4 End-to-End HMI Tests (`Playwright`)
- Automates browser interactions: loading plant scenarios, operating speed controls, toggling switchgear, submitting setpoint overrides, acknowledging alarms, and validating chart renders.

**Current state.** A Playwright project exists (`frontend/playwright.config.ts`, specs in `frontend/e2e/`) and runs in the `Frontend Lint, Test & Build` pipeline job. It drives the **built** HMI in Chromium against a **hermetic mock platform** that answers every `/api/v1/**` request inside the browser, aborts any path it does not model, and blocks every host but the local preview server on `127.0.0.1`. The suite covers the operator path — log in, read the overview, act on the simulation engine behind its confirmation, observe the result, log out — and the safety posture: the session token stays in memory, a backend that is not ready is reported as disconnected, and a refused control action is reported as a failure. The operator path also drives the **wall-clock speed factor** from the screen: the factor in force is displayed, a factor the operator asks for is confirmed by name and dispatched as `SET_SPEED`, and the request travels with the session token. The scenarios listed above that are not yet covered — alarm acknowledgement, chart rendering, switchgear toggling — remain future work.

The frontend also has a **component suite** (`Vitest`, 220 tests in 11 files, 97.95 % line coverage with an enforced 75 % floor) that covers the entry point, the shared components, the login flow, the telemetry hook, the API client and every SCADA view. The two suites are complementary: the component suite proves the HMI's units, the end-to-end suite proves the shipped artefact's operator path.

The component suite also covers the three screens that read the platform rather than asserting on its behalf: the historian query console (the rows the store holds, the empty store, the failed query, the equipment and tag filters and the row limit), the warranty screen (the recorded metrics, the container with no record, the refusal to query without a container identifier, the failed query) and the system-settings screen (the safety invariants the platform reports, the `UNVERIFIED` state when it does not answer, and the refusal to read the platform after the screen is closed).

---

## 3. Requirement Traceability Matrix

The backend suite is **flat**: every test module lives in `tests/` and is
named `test_*.py`. There is no `tests/unit/`, `tests/integration/`,
`tests/e2e/` or `tests/performance/` directory, and every path below was
checked against the tree.

| Requirement ID | Requirement Description | Implementation Module Path | Verification Test Suite |
| :--- | :--- | :--- | :--- |
| **SR-001** | Simulation Only default mode | `backend/app/core/config.py`, `backend/app/core/safety.py` | `tests/test_config.py`, `tests/test_safety_guardrails.py::test_validate_safety_invariants_success_in_dev_mode` |
| **SR-002** | Hardware interface prohibition | `backend/app/core/safety.py` | `tests/test_safety_guardrails.py::test_safety_invariants` |
| **SR-006** | Protection interlock precedence | `backend/app/models/battery/` | `tests/test_battery_bms.py::test_bms_command_validation`, `tests/test_pcs_bo_p.py::test_switchgear_breaker_interlocks_and_overcurrent_trip` |
| **SR-008** | Ingress command validation | `backend/app/controllers/command_log.py`, `backend/app/api/v1/` | `tests/test_control_architecture.py::test_ppc_non_finite_setpoint_rejection_audit_log`, `tests/test_auth_security.py::test_the_endpoint_answers_the_same_body_for_every_rejected_credential` |
| **SR-010** | Immutable audit log write | `backend/app/core/audit.py`, `backend/app/core/operator_journal.py`, `backend/app/core/audit_sequence.py` | `tests/test_operator_journal.py`, `tests/test_audit_sequence.py::test_the_intent_is_written_before_the_outcome` |
| **FR-EQP-001**| Multi-tier battery topology | `backend/app/topology/`, `backend/app/models/battery/` | `tests/test_plant_topology.py::test_reference_10mw_20mwh_plant_topology_loading`, `tests/test_plant_topology.py::test_variant_50mw_200mwh_multi_vendor_plant_loading` |
| **FR-EQP-005**| PCS efficiency & PQ curves | `backend/app/models/pcs/` | `tests/test_pcs_bo_p.py::test_pcs_pq_capability_circle_clamping_active_priority`, `tests/test_pcs_bo_p.py::test_pcs_ramp_rate_limiter` |
| **FR-CTL-004**| Frequency droop control | `backend/app/controllers/ppc.py`, `backend/app/controllers/ems.py` | `tests/test_control_architecture.py::test_ems_frequency_response_mode`, `tests/test_hypothesis_physics.py::test_hypothesis_fcr_droop_proportionality` |
| **FR-ENG-001**| Deterministic tick clock | `backend/app/simulation/clock.py` | `tests/test_simulation_engine.py::test_time_advances_correctly`, `tests/test_simulation_engine.py::test_invalid_clock_step` |
| **FR-ENG-003**| State snapshot & restore | `backend/app/simulation/snapshot.py` | `tests/test_simulation_engine.py::test_snapshot_restores_physical_equipment_states`, `tests/test_simulation_engine.py::test_snapshot_restores_step_counter_deterministically` |
| **FR-DAT-001**| TimescaleDB telemetry write | `backend/app/historian/recorder.py`, `backend/app/historian/service.py` | `tests/test_historian_recorder.py::test_the_recorder_records_the_measurements_the_plant_publishes`, `tests/test_historian_api.py` |
| **FR-PLG-001**| Vendor plugin loading | `plugins/registry.py`, `plugins/base.py` | `tests/test_plugin_framework.py::test_plugin_registration_and_api_compatibility`, `tests/test_vendor_plugins.py::test_catl_enerone_battery_plugin_instantiation` |
| **NFR-PERF-001**| 100 Hz simulation performance | `backend/app/simulation/runner.py` | `tests/test_simulation_runner.py::test_a_stop_freezes_the_clock`, `tests/test_simulation_runtime.py::test_single_step_advances_exactly_the_requested_number_of_ticks`; the endurance campaign `scripts/endurance_campaign.py` measures the achieved tick rate |
| **NFR-SECU-001**| RBAC & JWT auth on API | `backend/app/core/authentication.py`, `backend/app/core/rbac.py`, `backend/app/api/v1/auth.py` | `tests/test_auth_security.py::test_the_endpoint_answers_503_for_a_store_failure`, `tests/test_auth_security.py::test_the_endpoint_answers_429_for_a_throttle`, `tests/test_auth_session.py`, `tests/test_auth_revocation.py` |

**Two rows of this matrix are deliberately absent.** Earlier revisions of this
document listed *bit-exact scenario replay* and a *100 000-tick golden
baseline*. Neither exists: there is no `replay.py`, no golden telemetry file
and no such test. The nearest real evidence is the snapshot fingerprint of the
endurance campaign (`scripts/endurance_campaign.py`, 360 000 ticks and seed 42
in the nightly job) and
the property-based physics tests, both listed above.
