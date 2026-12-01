# PowerTwin — Software Architecture Specification

## 1. High-Level Architecture Overview

PowerTwin follows a modular, decoupled, event-and-tick-driven software architecture designed around clean domain separation, strict physical unit standards, deterministic execution, and safe system boundaries.

```mermaid
graph TD
    subgraph Frontend Layer
        HMI["React + TypeScript HMI"]
        SLD["Single-Line Diagram (SLD)"]
        Charts["Historian & Charting"]
    end

    subgraph API & Gateway Layer
        FastAPI["FastAPI REST Gateway"]
        Auth["RBAC & Security Guardrails"]
    end

    subgraph Core Engine Layer
        Clock["Deterministic Clock & Scheduler"]
        DAG["Execution DAG Engine"]
        State["Simulation State Store"]
    end

    subgraph Domain Models Layer
        Battery["Battery Physics Models (Cell/Rack/Container)"]
        PCS["PCS & Inverter Models"]
        BoP["BoP / Transformer / Switchgear Models"]
        Grid["Grid & POI Models"]
    end

    subgraph Control Systems Layer
        BMS["BMS Controller Models"]
        PPC["Power Plant Controller (PPC)"]
        EMS["Energy Management System (EMS)"]
    end

    subgraph External & Plugin Layer
        Plugins["Vendor Plugin Manager"]
        ProtoEmu["Protocol Emulators (Modbus TCP)"]
    end

    subgraph Persistence Layer
        DB["PostgreSQL + TimescaleDB"]
        Audit["Audit Logger"]
    end

    HMI --> FastAPI
    SLD --> FastAPI
    Charts --> FastAPI
    FastAPI --> Auth
    Auth --> Clock
    Clock --> DAG
    DAG --> State
    State --> Battery
    State --> PCS
    State --> BoP
    State --> Grid
    DAG --> BMS
    DAG --> PPC
    DAG --> EMS
    DAG --> Plugins
    ProtoEmu <--> State
    State --> DB
    Auth --> Audit
```

---

## 2. Component Decomposition

### 2.1 Core Simulation Engine (`backend/app/simulation/`)
- **Responsibility**: Manages the simulation lifecycle, deterministic clock ticks, model execution DAG, state serialization, and pause/step/resume commands.
- **Independence**: Has zero knowledge of HMI components, database drivers, or specific protocol schemas. Communicates via in-memory typed state records. An AST-scan test asserts that the package imports neither `backend.app.historian` nor `sqlalchemy` nor `asyncpg`.
- **Not yet implemented**: a deterministic **replay** of a recorded run. What exists is state **serialization and restore** (`snapshot.py`, `manager.py::restore_snapshot`) and the **scenario** framework (`scenario.py`, `scenario_runner.py`), which runs a defined sequence of events against the plant — not a re-execution of a past run from a recording.

### 2.2 Equipment Physical Models (`backend/app/models/`, `backend/app/equipment/`)
- **Responsibility**: Calculates physical state changes per tick using mathematical and electro-thermal equations.
- **Submodules**:
  - `models/battery/`: Equivalent circuit models (ECM), electrochemical thermal dynamics, SoC/SoH estimation.
  - `models/pcs/`: Inverter conversion efficiency, AC/DC power coupling, reactive power limits.
  - `models/bop/`: Transformer impedance, MV/HV switchgear breaker dynamics, HVAC thermal extraction.
  - `models/grid/`: POI voltage source, grid frequency dynamics, synthetic fault injection.
  - `models/meter/`: Metering and measurement models.
  - `equipment/`: The typed equipment interfaces every model implements, and the base class they share.

### 2.3 Control System Stack (`backend/app/controllers/`)
- **Responsibility**: Implements BESS operational logic across the control hierarchy.
- **Submodules**:
  - `equipment_controller.py`: Layer A — the equipment controller state machine, its startup sequence, command verification and rollback.
  - `ppc.py`: Layer B — active power regulation, Volt-VAR control, ramp rate limiters, grid code compliance functions.
  - `ems.py`: Layer C — high-level economic and operational dispatch engines (peak shaving, arbitrage, frequency response).
  - `command_log.py`: The auditable trail of every accepted and rejected command.
- **The BMS lives with the battery, not here.** The rack and master BMS state machines, the voltage/temperature protection limiters and the balancing logic are in `backend/app/models/battery/`; the controllers package holds the plant-level control hierarchy above them.

### 2.4 Protocol Emulators (`backend/app/communication/`)
- **Responsibility**: Translates internal simulation state to industrial communication protocols for CIL testing. **Modbus TCP is the only protocol implemented** (`modbus_server.py`, `modbus_datastore.py`), driven by the gateway service (`gateway_service.py`) that owns the command validation, the audit trail and the watchdog. `adapter.py` defines the adapter contract that a further protocol would implement; `example_external_controller.py` is a worked example of an external controller.
- **Boundary Rule**: Disabled by default. Writable registers map to validated command interfaces only. The listener is bound strictly to loopback.
- **Not yet implemented**: DNP3 and SunSpec. Neither appears anywhere in the source.

### 2.5 API Gateway (`backend/app/api/`)
- **Responsibility**: Exposes secure REST endpoints for configuration loading, topology, telemetry, historian queries, warranty metrics and control commands. The API registers **16 HTTP operations and no WebSocket route at all**; the HMI polls `GET /api/v1/overview` every 2 s over HTTP.

### 2.6 Persistence & Historian (`backend/app/historian/`)
- **Responsibility**: Stores plant configurations, equipment inventory, simulation runs, audit trails, command records, alarms and high-frequency time-series telemetry using TimescaleDB. The `recorder.py` and `wiring.py` files attach the recorder to the running plant from the application layer; `db.py` holds the readiness probe.
- **Adjacent packages**: `backend/app/warranty/` (the degradation model, its recorder and its wiring) and `backend/app/calibration/` (a **library-level prototype** that nothing in the running platform calls).

### 2.7 Frontend Web HMI (`frontend/`)
- **Responsibility**: Provides operators with visualization, single-line diagrams (SLD), interactive controls, alarm banners, and historical trends. Built with React and TypeScript. **20 views; ten read the backend and ten render the reference plant's illustrative equipment parameters.**

### 2.8 Plugin System (`plugins/`)
- **Responsibility**: Provides typed interfaces for the explicit built-in equipment and grid-service plugins. Plugins execute in-process; process/thread sandboxing and untrusted third-party plugin isolation are **NOT IMPLEMENTED**. `plugins/vendor/` holds illustrative vendor-specific models and `plugins/grid_services/` the seven grid-service plugins.

---

## 3. Core Architectural Invariants

### 3.1 Strict Physical Unit Standard (SI Units)
All internal variable definitions, interface payloads, and calculations **MUST** use explicit SI units:
- Voltage: Volts ($V$)
- Current: Amperes ($A$)
- Power (Active): Watts ($W$)
- Power (Reactive): Volt-Amperes Reactive ($VAR$)
- Energy: Joules ($J$) or Watt-hours ($Wh$)
- Temperature: Degrees Celsius ($^\circ C$) or Kelvin ($K$)
- Resistance: Ohms ($\Omega$)
- Capacitance: Farads ($F$)
- Frequency: Hertz ($Hz$)
- Time: Seconds ($s$) or Integer Ticks ($\mu s$)

### 3.2 State Value Qualification & Explicit Value Types
Every signals and interface object must cleanly distinguish between four distinct values:
1. **Requested Setpoint**: Desired target from operator/EMS.
2. **Accepted Command**: Validated target accepted by PPC/BMS after applying safety limits.
3. **Actual Output**: Physical state generated by PCS/battery dynamics.
4. **Measured Value**: Telemetry value reported by simulated sensors (including noise/accuracy tolerances).

Each measurement payload must adhere to the standard envelope
(`backend/app/equipment/models.py`):
```python
class TelemetryPoint(BaseModel):
    value: float
    unit: str            # explicit SI unit: V, A, W, VAR, degC, Hz, Ohm
    timestamp_ns: int    # simulation tick timestamp in nanoseconds
    quality: QualityFlag # GOOD, BAD, UNCERTAIN, STALE
    source_id: str       # entity ID of the sensor or component
```

### 3.3 Configuration-Driven Plant Topology
Plant layouts, equipment counts, container groupings, and transformer specifications are defined entirely via declarative YAML/JSON configuration files validated against Pydantic schemas. Zero plant topologies are hardcoded into model source code.

**The illustrative marker.** Every topology configuration model in `backend/app/topology/schema.py` inherits `IllustrativeConfigModel`, which carries an `illustrative: bool` field. The field **defaults to `True`**, so a parameter set that does not state its status is labelled rather than silently unlabelled — under-labelling is the dangerous direction, and `AGENTS.md` §2.14 requires illustrative parameters to be clearly labelled.

The marker exists at three levels:

| Level | Field | Meaning |
| :--- | :--- | :--- |
| Equipment item | `illustrative` on each container, PCS, transformer, switchgear, auxiliary, meter, POI, grid, controller and grid-service configuration | The parameters of that item are representative values, not validated data |
| Plant | `illustrative` on `PlantTopologyConfig` | The plant contains illustrative parameters |
| Runtime | `EquipmentMetadata.is_illustrative` on every equipment model | The label the configuration gave, carried into the reported equipment state and persisted by the historian |

The plant-level marker is **derived** from the items when the author does not state it, and the schema **refuses** a configuration that declares the plant validated while one of its items is illustrative: that contradiction would under-label the plant, so it is rejected at parse time. The plant factory (`backend/app/topology/factory.py`) passes the marker to every equipment it builds, and both shipped example configurations state it explicitly. `tests/test_illustrative_parameters.py` asserts all of that.
