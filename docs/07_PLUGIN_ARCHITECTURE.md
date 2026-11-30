# PowerTwin Plugin Architecture

## 1. Purpose and implementation status

Plugins are trusted Python classes that can be registered with the simulation
plugin registry. They provide a common metadata, configuration, lifecycle, and
simulation-task contract.

This document describes the **current implementation**, not a promise that
every equipment category is already integrated into the running plant. The
default plant factory explicitly registers a small set of built-in classes.
It uses the registry to instantiate battery and PCS plugins; other categories
may require additional factory, scheduler, or network wiring. The HMI Plugin
Manager is an illustrative view, not a plugin installer or activation
interface.

## 2. Manifest

The implemented Pydantic schema is `plugins.manifest.PluginManifest`:

- `plugin_id`: unique ID used by topology configuration and registry lookup.
- `name`: human-readable name.
- `version`: plugin version; defaults to `1.0.0`.
- `api_version`: PowerTwin plugin API version; defaults to `0.1.0`.
- `category`: one of the values in `PluginCategory` (including `BATTERY`,
  `PCS`, `GRID`, `AUXILIARY`, `CONTROLLER`, `METER`, `TRANSFORMER`,
  `SWITCHGEAR`, and `GRID_SERVICE`).
- `author`, `capabilities`, and `dependencies`: descriptive metadata and
  declared plugin dependencies.

The registry currently compares the major component of `api_version`; it does
not validate a full semantic-version range.

## 3. Equipment simulation plugin interface

Equipment simulation plugins subclass `BasePlugin`, which is also a
`SimulationTask`. Implement:

- `manifest` — return a `PluginManifest`.
- `validate_config(config)` — reject invalid configuration before initialization.
- `initialize(config)` — initialize the model and its state.
- `step_plugin(ctx, delta_t_s)` — update the model using simulation context
  and simulation time, not uncontrolled wall-clock time.
- `shutdown()` — release plugin-owned resources.

The scheduler calls `execute(ctx)` on each task. `BasePlugin.execute` skips
disabled or faulted plugins, marks a plugin faulted if `step_plugin` raises,
emits a plugin-fault event, and re-raises the error to the simulation scheduler.
The plugin is not an OS-level isolation boundary.

Plugins start disabled at the base class. The registry validates, initializes,
and keeps instances disabled until `enable_plugin()` is called. The plant
factory explicitly enables the battery and PCS instances it installs.

See `plugins/base.py`, `plugins/registry.py`, and
`tests/test_plugin_framework.py` for the concrete interface and lifecycle
tests.

## 4. Registration and plant integration

Plugins are not discovered from arbitrary user-provided paths. Code must be
present in the trusted application source and registered explicitly through
`PluginRegistry.register_plugin_class()`.

`PlantTopologyFactory._ensure_reference_plugins_registered()` registers the
generic battery, generic PCS, dummy grid, and dummy auxiliary classes by
default. The configured plant currently creates registry-backed plugin
instances for battery containers and PCS units. For those plant paths, the
factory expects the associated physical model to be compatible with
`GenericBatterySystemModel` or `GenericPCSModel`; a new model type needs
explicit factory and network integration to become the plant's authoritative
equipment model.

The topology schema has plugin IDs for other equipment categories, but a
schema field or registered manifest alone does not prove that the corresponding
plugin is instantiated and scheduled. Verify the actual factory path and add
integration tests before describing such a plugin as active in the plant.

Grid-service implementations under `plugins/grid_services/` use the separate
`GridServiceInterface`; they are not `BasePlugin` simulation tasks and are not
automatically loaded through `PluginRegistry`.

## 5. Trust and failure boundaries

- Only use reviewed, trusted plugin source. Registered plugins execute in the
  backend process with its operating-system permissions. There is no
  process/thread sandbox or restriction preventing plugin code from opening
  sockets or accessing files.
- Do not use a plugin to connect to, discover, command, or write to physical
  equipment. The default application is simulation-only; external hardware
  integration is not authorized by plugin registration.
- Validate plugin configuration, finite values, operational limits, time
  assumptions, and output quality at the plugin boundary.
- A plugin exception faults the plugin and is passed to the scheduler. Do not
  assume the exception handler itself validates a model's safety or provides a
  certified safe state.
- Plugins are not automatically loaded or enabled by a UI action or by the
  presence of a source file.

Vendor-named plugin examples and their parameters are illustrative unless
validated against authoritative manufacturer documentation or test data.
