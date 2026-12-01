# PowerTwin User Manual

This manual explains how to build and run the local simulator, use the HMI,
select a plant topology, and add trusted simulation plugins.

> [!CAUTION]
> **SIMULATION ONLY.** PowerTwin is not a live BESS controller, certified
> protection system, or substitute for an emergency stop. The standard local
> stack does not connect to or command physical equipment. Do not use
> illustrative model values as manufacturer-validated data.

## 1. What runs

The root [`docker-compose.yml`](../docker-compose.yml) builds and starts:

- **`timescaledb`** — persistent database for historian data.
- **`migrate`** — one-shot database schema migration. An `Exited (0)` status is
  expected after it completes.
- **`backend`** — FastAPI API and simulation runtime, built from this checkout.
- **`frontend`** — the React HMI served by Nginx.

The default topology is the illustrative 10 MW / 20 MWh plant in
[`configs/reference_10mw_20mwh.yaml`](../configs/reference_10mw_20mwh.yaml).
Its parameters are examples, not validated equipment specifications. The
simulation tick is 10 ms (100 Hz); simulation time is separate from wall-clock
pacing.

## 2. Prerequisites

- Docker Engine and Docker Compose v2.
- The repository checkout.
- Host ports `5173`, `8000`, and `5432` available. Compose publishes them on
  loopback only.

Python and Node.js are not required to run the Compose stack. They are needed
only for the repository's non-container test and frontend development
commands. Python 3 is also optional for the secret-generation example below.

## 3. Build and start locally

Run these commands from the repository root.

### 3.1 Configure local secrets

Copy the ignored environment template:

```bash
cp .env.example .env
```

Edit `.env` and set:

- `POSTGRES_PASSWORD` to a unique secret of at least 20 characters.
- `POWERTWIN_DEV_PASSWORD` to a password of your choice for local HMI login.
- Leave `POSTGRES_DB=powertwin_db` unless you have deliberately created a
  different database. This is the database name, not a place to paste a
  generated password.

To generate a database secret locally, for example:

```bash
python3 -c 'import secrets; print(secrets.token_urlsafe(32))'
```

Paste the generated value into `.env`; do not commit `.env` or share its
contents. The development password is shared by the three development
accounts and is not the production authentication mechanism.

### 3.2 Build and launch the stack

```bash
docker compose config --quiet
docker compose build
docker compose up -d
```

Compose builds the backend and frontend from the checked-out source, waits for
the database health check, runs the migration, then starts the backend and
frontend. Check service status and backend readiness:

```bash
docker compose ps -a
curl -fsS http://127.0.0.1:8000/health/readiness
```

The one-shot `migrate` service should show `Exited (0)`. Open:

| Service | Address |
| --- | --- |
| HMI | <http://127.0.0.1:5173> |
| API | <http://127.0.0.1:8000/api/v1> |
| Interactive API docs | <http://127.0.0.1:8000/api/v1/docs> |
| Readiness check | <http://127.0.0.1:8000/health/readiness> |

The host ports are bound to `127.0.0.1`; do not change them to expose the
writable API to an untrusted network.

### 3.3 Login

Use one of these usernames and the `POWERTWIN_DEV_PASSWORD` from `.env`:

| Username | Role | Typical permissions |
| --- | --- | --- |
| `observer` | Observer | Read telemetry and plant configuration |
| `engineer` | Engineer | Read data and modify simulation state |
| `admin` | Administrator | Engineer permissions plus system administration |

The HMI keeps the session token in browser memory. Log out when finished.
Development accounts are available only in development/testing mode.

## 4. Use the simulator

### 4.1 Navigate and inspect

After login, use the left navigation to open the plant views:

- **Plant Overview** shows live engine telemetry such as active/reactive power,
  state of charge, grid frequency, alarms, and the simulation clock.
- **Plant Configuration** shows the topology actually loaded by the backend,
  including its source path, ratings, equipment list, and whether values are
  illustrative.
- **Single-Line Diagram**, **Battery Systems**, **BMS**, **PCS / Inverters**,
  **Transformers & Switchgear**, **Grid & POI**, **Equipment Controller**,
  **PPC**, and **EMS Dispatch** provide equipment and subsystem views.
- **Alarms & Events** shows the current active-alarm summary.
- **Historian** can query telemetry, command records, and alarm records. Enter
  an equipment ID and/or telemetry tag to filter; choose a row limit and press
  **RUN QUERY**.

Every page that shows simulated or illustrative information should be treated
as such. The subsystem screens are not a replacement for the live topology
inventory or API source of truth.

### 4.2 Control simulation time

Open **Simulation Control**. The screen reports engine state and the active
wall-clock speed factor. Available controls ask for confirmation before
dispatch:

- **START**, **PAUSE**, and **STOP** change the simulation engine lifecycle.
- **SINGLE STEP (+10ms)** advances one 10 ms simulation tick.
- **RESET SIMULATION** resets the simulation clock/state.
- **SET SPEED** accepts a factor from `0` to `100`; `0` means unpaced
  simulation, not zero simulation progress.

The backend validates the command and records control attempts and outcomes in
the operator-action journal. Read the feedback status after each command. If
the result says `AUDIT_DEGRADED`, the action ran but its outcome was not
recorded: check the engine state before attempting that action again.

### 4.3 Scenario and plugin pages

The current **Scenario Manager** displays a reference profile; it does not
provide a scenario-file picker or arbitrary scenario upload. The current
**Plugin Manager** is an informational summary; it does not install, upload,
or activate plugins. Plugins are added to source code and an explicit
allow-list as described in [Section 7](#7-extend-the-simulator-with-a-plugin).

## 5. Select a different plant topology

The backend builds its plant at startup from `TOPOLOGY_CONFIG_PATH`. The
container image includes the example topologies under `/app/configs`. To use
the 50 MW / 200 MWh example, set this in the repository-root `.env`:

```dotenv
TOPOLOGY_CONFIG_PATH=/app/configs/variant_50mw_200mwh.yaml
```

Then recreate the stack:

```bash
docker compose up -d --build
```

Both checked-in example topologies are illustrative. Plant and equipment
topology is validated when loaded; unknown fields, invalid ratings, or
unregistered plugin IDs are errors. If you add a topology file, place it in
`configs/` so it is included in the backend image, set the container path in
`.env`, and rebuild. The runtime refuses an illustrative topology in
production.

## 6. Logs, shutdown, and common problems

Follow service logs when startup or requests fail:

```bash
docker compose logs --tail=100 backend frontend migrate timescaledb
```

Stop the services but keep database and operator-journal volumes:

```bash
docker compose down
```

To remove the volumes as well:

```bash
docker compose down -v
```

**Warning:** `down -v` permanently deletes the local database and operator
journal data.

### Troubleshooting

- **Migration says a database does not exist:** verify `POSTGRES_DB` in `.env`
  matches a database in the existing PostgreSQL volume. The default local
  database is `powertwin_db`. Changing the environment variable does not
  rename or create a database in an already-initialized volume; do not delete
  the volume just to correct this name.
- **Migration says password authentication failed for `powertwin`:** the
  existing volume keeps the database role password from its original
  initialization; changing `POSTGRES_PASSWORD` in `.env` does not update that
  role. Open a local PostgreSQL prompt with
  `docker compose exec timescaledb psql -U powertwin -d postgres`, run
  `\password powertwin`, and enter the value currently set as
  `POSTGRES_PASSWORD` when prompted. Then exit with `\q`, remove only the
  failed one-shot migration container using `docker compose rm -f migrate`,
  and run `docker compose up -d` again. The password prompt avoids putting the
  secret in shell history or SQL text.
- **`ERR_CONNECTION_REFUSED` at `127.0.0.1:5173`:** check that Docker is
  running, then inspect `docker compose ps -a` and the frontend/backend logs.
  The frontend waits for a healthy backend, which in turn waits for the
  migration to finish.
- **`docker compose config` reports a missing password:** set
  `POSTGRES_PASSWORD` in the root `.env`; Compose deliberately refuses to
  start the database without it.
- **Login fails:** verify the username is `observer`, `engineer`, or `admin`,
  and that the password matches `POWERTWIN_DEV_PASSWORD` in the root `.env`.
  If it was not set, the backend generated a random process-scoped password;
  set it explicitly and recreate the backend with
  `docker compose up -d --force-recreate backend`.
- **HMI loads but reports no plant:** check backend logs and
  `TOPOLOGY_CONFIG_PATH`. A missing or invalid topology is reported rather
  than silently replaced by another plant.
- **A port is already in use:** stop the other local service using that port
  or choose a reviewed, loopback-only host port mapping in Compose.

## 7. Extend the simulator with a plugin

### 7.1 Understand the current plugin boundary

Plugins are Python classes executed inside the backend process and deterministic
simulation scheduler. They are **not sandboxed** and may access the process's
filesystem and network. Only add code you trust and have reviewed. The
application does not load arbitrary Python files from user-provided paths.

The base class and manifest are defined in
[`plugins/base.py`](../plugins/base.py) and
[`plugins/manifest.py`](../plugins/manifest.py). The explicit built-in
registration list is in
[`backend/app/topology/factory.py`](../backend/app/topology/factory.py).
Current plant-topology construction initializes plugins for battery containers
and PCS units. Other categories need explicit factory wiring before their
topology `plugin_id` can instantiate them. The Plugin Manager screen is not a
runtime installer.

### 7.2 Implement and register a plugin

1. **Start from an existing implementation** in
   [`plugins/generic_battery.py`](../plugins/generic_battery.py),
   [`plugins/generic_pcs.py`](../plugins/generic_pcs.py), or a vendor example
   under [`plugins/vendor/`](../plugins/vendor/). Keep the equipment model,
   controller behavior, and communications concerns separate.
2. **Implement `BasePlugin`** and the standardized equipment interface for
   the intended category. Supply:
   - a unique manifest `plugin_id`, semantic version, supported API version
     (`0.1.0` currently), category, capabilities, and dependencies;
   - `validate_config`, which rejects invalid, non-finite, or out-of-range
     parameters;
   - `initialize`, `step_plugin`, and `shutdown`;
   - deterministic simulation behavior using the supplied simulation context
     and tick duration. Keep units explicit and validate commands at the
     relevant boundaries.
3. **Add the class to the allow-list** in
   `PlantTopologyFactory._ensure_reference_plugins_registered`. Registration
   checks the major plugin API version; it is not a code sandbox or a
   signature/trust check.
4. **Select the exact manifest ID in topology YAML.** For example, a battery
   container's `plugin_id` must match the plugin's `manifest.plugin_id`.
   Preserve `illustrative: true` unless the parameters have actually been
   validated against authoritative documentation or test data.
5. **Add tests** for manifest compatibility, valid and invalid configuration,
   initialization, deterministic stepping, state/telemetry, and shutdown.
   Confirm the topology factory builds the new plugin from YAML. Run the
   focused plugin/topology tests and then the broader project checks.
6. **Rebuild and restart** the local stack with `docker compose up -d --build`,
   then verify the backend logs and **Plant Configuration** screen.

The registry leaves new plugin instances disabled until explicitly enabled;
the plant factory handles enablement for configured instances. A plugin fault
disables that instance and is reported to the simulation scheduler; this is
fault containment, not certified equipment protection. Never bypass BMS,
PCS, interlock, watchdog, or emergency-stop protections.

Vendor plugin IDs currently in source include `CATL_EnerOne_v1`,
`Tesla_Megapack_v1`, `SMA_SunnyCentral_v1`, and `Sungrow_SC5000_v1`. Their
presence does not establish manufacturer accuracy. Consult
[Plugin Architecture](./07_PLUGIN_ARCHITECTURE.md) for the plugin API and
limitations.

## 8. Developer checks

The backend and HMI test commands and CI gates are documented in the
[repository README](../README.md) and [CI/CD guide](./CI_CD_GUIDE.md). For
focused plugin/topology changes, from the repository root:

```bash
PYTHONPATH=. pytest tests/test_vendor_plugins.py tests/test_plant_topology.py
```

Run formatting, lint, type checks, the full test suite, and the coverage gate
before treating a plugin change as complete.

## 9. Related documentation

- [Software architecture](./02_SOFTWARE_ARCHITECTURE.md)
- [Plugin architecture](./07_PLUGIN_ARCHITECTURE.md)
- [HMI specification](./09_HMI_SPECIFICATION.md)
- [Deployment and cybersecurity](./11_DEPLOYMENT_AND_CYBERSECURITY.md)
- [Known limitations](./POWER_TWIN_KNOWN_LIMITATIONS.md)