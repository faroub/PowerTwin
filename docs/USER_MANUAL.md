# PowerTwin User Manual

> [!CAUTION]
> **SIMULATION ONLY.** PowerTwin is not certified protection equipment or a
> live BESS control system. Its BMS, interlocks, plant models, and vendor
> examples do not replace certified hardware or validated engineering studies.
> Do not connect this application to physical equipment or an untrusted
> network. Hardware integration and automatic discovery are not enabled.

This manual explains how to build and start the local simulator, use the HMI,
configure a simulated plant, and extend the source with trusted plugins. It
describes the behavior implemented in the repository; screens or interfaces
marked **illustrative** are not operational features.

## 1. Requirements

For the integrated local stack, install Docker Engine and the Docker Compose
plugin. The Compose deployment builds the backend and frontend images, starts
TimescaleDB, applies database migrations, then starts the backend and HMI.
Python 3.12+ and Node.js 20+ are needed only when running the development
checks or modifying those parts of the source.

## 2. Configure, build, and start

Run commands from the repository root.

1. Create a local environment file:

   ```bash
   cp .env.example .env
   ```

2. Edit `.env` and set unique, strong values for:

   - `POSTGRES_PASSWORD` — required by Compose; use at least 20 characters.
   - `POWERTWIN_DEV_PASSWORD` — the shared local development login password
     for `observer`, `engineer`, and `admin`.

   Keep `.env` private and never commit it. The development password is passed
   only to the backend. Do not rely on an automatically generated password:
   when no value is configured, the backend generates a process-only secret
   that is not logged, so there is no password to retrieve after startup.

3. Build the images and start the stack:

   ```bash
   docker compose up --build -d
   ```

   Compose waits for TimescaleDB, runs the one-shot `migrate` service, and
   starts the backend after migration succeeds.

4. Check service health:

   ```bash
   docker compose ps
   curl -sS http://127.0.0.1:8000/health/readiness
   ```

   `timescaledb`, `backend`, and `frontend` should report healthy; the
   one-shot `migrate` service should show that it exited successfully. Use
   `docker compose logs -f backend` or `docker compose logs -f frontend` to
   inspect service logs.

5. Open the HMI at <http://127.0.0.1:5173>. Use the explicit IPv4 loopback
   address; the published ports are intentionally not exposed on other
   interfaces.

The REST API is at `http://127.0.0.1:8000/api/v1`; interactive API
documentation is at `http://127.0.0.1:8000/api/v1/docs`.

### Stop the stack and manage data

```bash
docker compose down
```

This stops and removes the containers but keeps the database and operator
journal volumes. To permanently delete the database and journal data as well:

```bash
docker compose down -v
```

Do not use `-v` unless you intend to erase that persisted data.

## 3. Sign in and navigate the HMI

In the local development environment, the available usernames are:

| Username | Role | Typical permissions |
| --- | --- | --- |
| `observer` | Observer | Read telemetry and plant configuration |
| `engineer` | Engineer | Observer permissions plus simulation modification, scenario execution, and fault-injection permissions |
| `admin` | Administrator | Engineer permissions plus system and plugin-management permissions |

All three accounts use the `POWERTWIN_DEV_PASSWORD` value from `.env`. These
development accounts are not production identities. Production accounts have
to be provisioned separately.

The sidebar groups plant monitoring, simulation controls, alarms, historian,
and system information into separate views. The session token remains in
browser memory; signing out ends the browser session.

The following workflow is a safe way to begin:

1. **Check Plant Configuration** to confirm which topology actually loaded
   and whether its values are marked illustrative.
2. **Check Plant Overview** for connection state and simulated telemetry.
3. Open **Simulation Control**. Actions require confirmation:
   - **START** begins the simulation.
   - **PAUSE** freezes it at a tick boundary; **START** resumes it.
   - **SINGLE STEP** advances one tick (10 ms at the default 100 Hz) and
     leaves the engine paused.
   - **STOP** stops the run; **RESET SIMULATION** resets the simulation state
     and clock.
   - The speed factor is bounded from `0` to `100`. `1` is real-time pacing;
     `0` is unpaced execution and may consume substantial CPU.
4. Review the confirmation before accepting an action. The backend validates
   commands and records operator actions. If the HMI reports an audit failure
   after an action, check the engine state and audit status before retrying.
5. Use the **Historian** and **Warranty Metrics** views to inspect data only
   after the running simulation has produced it. Warranty calculations are
   illustrative, not manufacturer-validated.

### Views that are illustrative or incomplete

The **Scenario Manager**, **Plugin Manager**, and **Equipment Library** HMI
views are illustrative summaries. They do not provide scenario authoring,
plugin upload/activation, or a validated equipment catalog. The backend has
scenario and plugin code, but those screens do not expose those capabilities
as complete operator workflows. Some other equipment/control views also show
illustrative summaries rather than live, independently configurable devices.
Use the API documentation and source-backed status in the plant view rather
than assuming a displayed card represents a live feature.

## 4. Configure a simulated plant

The default Compose stack loads
`/app/configs/reference_10mw_20mwh.yaml`, a reference topology whose values
are explicitly illustrative. Another example topology is
[`configs/variant_50mw_200mwh.yaml`](../configs/variant_50mw_200mwh.yaml).

To try a different topology:

1. Add or edit a YAML file under the repository's `configs/` directory.
2. Set `TOPOLOGY_CONFIG_PATH` in `.env` to its **container path**, for example:

   ```dotenv
   TOPOLOGY_CONFIG_PATH=/app/configs/my_simulation.yaml
   ```

3. Rebuild and restart the backend:

   ```bash
   docker compose up --build -d backend
   ```

The backend image copies the repository's `configs/` directory to
`/app/configs/`. The topology is loaded at backend startup; editing a file
without restarting the backend does not change the running plant.

Topology values use the schema's engineering units: power in watts, energy in
watt-hours, voltage in volts, and apparent power in volt-amperes. The schema
defaults equipment to `illustrative: true`. Set it to `false` only after
validating the parameters against authoritative documentation or test data,
and ensure the plant and all equipment markers agree. See the
[topology schema](../backend/app/topology/schema.py) and
[reference topology](../configs/reference_10mw_20mwh.yaml).

## 5. Extend PowerTwin with a plugin

### What plugin support currently means

Plugins are Python source code trusted and shipped with the application; they
are not uploaded or discovered dynamically from arbitrary paths. The HMI
Plugin Manager is not an installer or runtime enable/disable control.
Registered plugin code runs inside the backend process with that process's
permissions. **Do not install or run untrusted plugins.** There is no
OS-level plugin sandbox.

The general task plugin contract is `BasePlugin` in
[`plugins/base.py`](../plugins/base.py). A plugin supplies a `PluginManifest`,
configuration validation and initialization, a deterministic
`step_plugin(ctx, delta_t_s)` implementation, and `shutdown()`. Choose a
simulation phase (1–6) and task priority deliberately; see the
[simulation phase specification](./04_SIMULATION_ENGINE_SPECIFICATION.md).
Use the seeded random source on the simulation context rather than uncontrolled
randomness or wall-clock time.

The registry's API compatibility check currently compares the major component
of `api_version`; it does not enforce a full semantic-version range. The
`PluginManifest` schema and valid category values are defined in
[`plugins/manifest.py`](../plugins/manifest.py).

### Add and test an equipment plugin

1. Add a module beneath `plugins/` (for example,
   `plugins/vendor/my_battery.py`). Follow the closest existing implementation,
   such as [`plugins/generic_battery.py`](../plugins/generic_battery.py) or a
   vendor example under `plugins/vendor/`.
2. Subclass `BasePlugin`. Give the plugin a unique `plugin_id`, version,
   current `api_version`, category, author, capabilities, and dependencies.
   Validate configuration before initializing state. Implement the actual
   equipment behavior and telemetry contract; do not make a placeholder look
   operational.
3. Register the trusted class explicitly. The default plant factory
   auto-registers only its built-in reference classes; it does not scan
   `plugins/` or automatically register the vendor example modules. For a
   plugin intended for topology-based use, update
   `PlantTopologyFactory._ensure_reference_plugins_registered()` and add it
   to the appropriate plant-building path.
4. For battery and PCS plugins, check the factory's model expectations:
   the configured plant currently uses `GenericBatterySystemModel` and
   `GenericPCSModel` as the authoritative models. A plugin that does not
   provide a compatible model needs explicit factory/network integration;
   merely setting its `plugin_id` in YAML is not sufficient.
5. Add focused tests for manifest/API compatibility, valid and invalid
   configuration, initialization, lifecycle, deterministic stepping,
   fault handling, and integration into the plant. A standalone registry/task
   pattern is demonstrated in
   [`tests/test_plugin_framework.py`](../tests/test_plugin_framework.py).
6. Only after registration and integration are tested, select the exact
   plugin ID in a simulation topology, validate the topology, and rebuild the
   backend image.

The default plant factory does not currently wire every plugin category into
the running plant. Grid-service classes under `plugins/grid_services/` use a
separate `GridServiceInterface`; they are not automatically loaded as
`BasePlugin` tasks. Grid, auxiliary, transformer, switchgear, and controller
extensions may require additional factory, scheduler, and network integration.
Do not treat a registered manifest or an HMI listing as proof that an extension
is active in the simulation.

All plugin parameters that are not validated against manufacturer documents
or test data must remain clearly labelled illustrative. Vendor-named examples
in this repository are not a claim of manufacturer accuracy.

## 6. Developer build and verification

The integrated deployment is built with:

```bash
docker compose build
```

For backend verification, install Python dependencies as described in
[`README.md`](../README.md), then run from the repository root:

```bash
PYTHONPATH=. ruff format --check backend plugins tests scripts deployment
PYTHONPATH=. ruff check backend plugins tests scripts deployment
PYTHONPATH=. mypy --config-file backend/pyproject.toml backend plugins scripts
PYTHONPATH=. pytest
```

For frontend verification:

```bash
cd frontend
npm ci
npm run lint
npm test
npm run test:coverage
npm run build
npm run test:e2e
```

The first Playwright run may require installing its browser:
`npx playwright install --with-deps chromium`.

## 7. Troubleshooting

- **A service is not healthy:** run `docker compose ps` and inspect the
  relevant service with `docker compose logs backend` or
  `docker compose logs timescaledb`.
- **The HMI does not load:** confirm the frontend is healthy and open
  `http://127.0.0.1:5173` on the same host running Docker.
- **Login fails:** confirm `.env` contains `POWERTWIN_DEV_PASSWORD`, then
  recreate the backend with `docker compose up -d --force-recreate backend`.
  The dev account password is not logged.
- **No plant is attached:** confirm `TOPOLOGY_CONFIG_PATH` points to a file
  included under `configs/`, then rebuild and recreate the backend. Check the
  backend logs for the topology parse or validation error.
- **A plugin ID is rejected or has no effect:** check the manifest ID, explicit
  class registration, topology validator, and plant-factory integration.
  Configuration alone does not dynamically load plugin code.

## 8. Further documentation

- [System architecture](./02_SOFTWARE_ARCHITECTURE.md)
- [Simulation engine](./04_SIMULATION_ENGINE_SPECIFICATION.md)
- [Plugin architecture and current implementation](./07_PLUGIN_ARCHITECTURE.md)
- [Known limitations](./POWER_TWIN_KNOWN_LIMITATIONS.md)
- [Deployment and cybersecurity](./11_DEPLOYMENT_AND_CYBERSECURITY.md)
- [CI and local validation](./CI_CD_GUIDE.md)
