# PowerTwin — Modular Industrial BESS Simulator & Emulator Platform

> [!CAUTION]
> **SAFETY & SIMULATION-ONLY DISCLAIMER**:
> PowerTwin operates strictly in **SIMULATION ONLY** mode (`SIMULATION_ONLY = True`).
> It is a software simulation, emulation, and Controller-in-the-Loop (CIL) testing platform for power systems engineering, control algorithm verification, and SCADA Web HMI testing.
> It is **NOT** certified battery safety protection hardware or a live BESS control system.

---

## 1. Executive Summary

PowerTwin is a modular, high-performance industrial Energy Storage System (BESS) simulator and emulator platform. It features a $100\text{ Hz}$ integer nanosecond tick simulation engine, 12 standardized domain equipment interfaces, a 3-tier control hierarchy (Equipment Controller, PPC, EMS), a SCADA Web HMI, an isolated Modbus TCP CIL protocol gateway, and vendor equipment plugins for CATL, Tesla, SMA, and Sungrow systems.

---

## 2. Key Platform Features

- **100 Hz Deterministic Simulation Engine**: Integer nanosecond clock ($10\text{ ms}$ tick step), 6-phase DAG scheduler, seeded random number generator (`seed=42`), bit-exact replay determinism, and full state snapshot serialization.
- **Single Equipment Ownership Model**: Every configured asset corresponds to exactly ONE authoritative runtime model instance across scheduler, control hierarchy, electrical network, and historian.
- **3-Tier Control Architecture**:
  - **Layer A Equipment Controller**: State-machine device startup/shutdown sequencing with command result verification and automatic rollback.
  - **Layer B Power Plant Controller (PPC)**: POI active/reactive power regulation, apparent power circle clamping ($P^2 + Q^2 \le S_{\text{max, eff}}^2$), and capability-aware unit allocation.
  - **Layer C Energy Management System (EMS)**: Multi-container power limit aggregation, dispatch feasibility checking, and frequency response droop control.
- **Isolated Modbus TCP CIL Protocol Gateway**: Bound strictly to loopback (`127.0.0.1:5020`), read-only telemetry registers (`0x0000`–`0x000C`), command write registers (`0x0064`–`0x006C`) routed to plant EMS dispatch loop, watchdog heartbeat tracking ($5\text{s}$ timeout).
- **20-View SCADA Web HMI**: React 18 + TypeScript SCADA dashboard with interactive Single-Line Diagram (SLD), real-time telemetry display, and explicit **"SIMULATED DATA ONLY"** labeling.
- **Zero Silent Data Loss Historian**: Thread-safe in-memory ring buffer with emergency append-only disk overflow fallback.

---

## 3. Quick Start & Local Execution

### 3.1 Run the platform locally

The local stack is four Compose services: `timescaledb`, a one-shot `migrate`
that applies the schema, the `backend` and the `frontend`. Every published
port is bound to the loopback interface, so nothing is reachable from the
network.

**Prerequisites:** Docker Engine with the Compose plugin. Python 3.12+ and
Node 20+ are only needed if you want to run the backend or the HMI outside a
container.

**Step 1 — create the ignored environment file and fill in the two secrets:**

```bash
cp .env.example .env
```

`.env` is git-ignored: never commit a filled-in copy. Set at least these two
values in it:

| Variable | Why it is needed |
| --- | --- |
| `POSTGRES_PASSWORD` | The historian's database password. Compose uses the fail-fast form `${POSTGRES_PASSWORD:?...}`, so an unset value aborts the start-up instead of opening the database with a guessable password. Use at least 20 characters. |
| `POWERTWIN_DEV_PASSWORD` | The shared password of the three local-only accounts (`observer`, `engineer`, `admin`) — this is how you log in. It is handed to the `backend` container alone and is never logged. Without it the backend generates a random per-process password that it cannot log and that you therefore cannot log in with. |

**Step 2 — start the platform:**

```bash
docker compose up -d --build
```

The services start in dependency order: `timescaledb` becomes healthy, `migrate`
applies the schema once and exits 0, and only then does `backend` start.

**Step 3 — confirm that it came up:**

```bash
docker compose ps
curl -s http://127.0.0.1:8000/health/readiness | python3 -m json.tool
```

**URLs — every one of them is loopback-only:**

| What | URL |
| --- | --- |
| Web HMI | <http://127.0.0.1:5173> |
| REST API | <http://127.0.0.1:8000/api/v1> |
| Interactive API documentation | <http://127.0.0.1:8000/api/v1/docs> |
| Readiness probe | <http://127.0.0.1:8000/health/readiness> |

**Step 4 — log in:** open the HMI, enter any of `observer`, `engineer` or
`admin` as the username, and enter the `POWERTWIN_DEV_PASSWORD` value from
your `.env` as the password. The same credentials work against the API:

```bash
curl -s -X POST http://127.0.0.1:8000/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"<the value of POWERTWIN_DEV_PASSWORD>"}'
```

**Step 5 — shut down:**

```bash
docker compose down      # stop the services, keep the database volume
docker compose down -v   # stop the services and delete the database volume
```

The running plant is the **illustrative reference plant**
(`/app/configs/reference_10mw_20mwh.yaml` inside the backend container). Its
parameters are representative values that were not validated against any
manufacturer document — it is a simulation reference, not a description of a
real plant. Set `TOPOLOGY_CONFIG_PATH` in `.env` to the topology of another
plant to run a different one; a production deployment sets its own topology,
and the backend refuses to build an illustrative plant in production.

> The `backend` container runs as `SIMULATION ONLY`. The Modbus TCP protocol
> gateway, external controller writes, hardware integration and automatic
> device discovery are all disabled by default and stay disabled here.

### 3.2 Backend Tests & Verification

These are the same gates the CI pipeline runs.

```bash
# Verify formatting
PYTHONPATH=. ruff format --check backend plugins tests scripts deployment

# Run linter
PYTHONPATH=. ruff check backend plugins tests scripts deployment

# Run static type checker
PYTHONPATH=. mypy --config-file backend/pyproject.toml backend plugins scripts

# Run complete pytest suite with coverage
PYTHONPATH=. pytest --cov=backend/app --cov=plugins --cov-branch \
  --cov-report=json:coverage.json \
  -W "error::pytest.PytestUnraisableExceptionWarning"

# Enforce the coverage policy
python scripts/check_coverage.py coverage.json
```

### 3.3 Frontend Web HMI Build & Tests

```bash
cd frontend

# Run TypeScript type check
npm run lint

# Run Vitest component tests
npm test

# Run the coverage gate
npm run test:coverage

# Build production Web HMI bundle
npm run build

# Run the Playwright end-to-end path against the built bundle
# (first run only: npx playwright install --with-deps chromium)
npm run test:e2e
```

---

## 4. Documentation Index

- [docs/USER_MANUAL.md](docs/USER_MANUAL.md)
- [docs/07_PLUGIN_ARCHITECTURE.md](docs/07_PLUGIN_ARCHITECTURE.md)
- [docs/POWER_TWIN_IMPLEMENTATION_STATUS.md](docs/POWER_TWIN_IMPLEMENTATION_STATUS.md)
- [docs/POWER_TWIN_REQUIREMENTS_TRACEABILITY.md](docs/POWER_TWIN_REQUIREMENTS_TRACEABILITY.md)
- [docs/POWER_TWIN_KNOWN_LIMITATIONS.md](docs/POWER_TWIN_KNOWN_LIMITATIONS.md)
- [docs/POWER_TWIN_REMAINING_WORK.md](docs/POWER_TWIN_REMAINING_WORK.md)
- [docs/20_SYSTEM_INTEGRATION_AND_RELEASE_READINESS_REPORT.md](docs/20_SYSTEM_INTEGRATION_AND_RELEASE_READINESS_REPORT.md)
- [docs/CI_CD_GUIDE.md](docs/CI_CD_GUIDE.md)
