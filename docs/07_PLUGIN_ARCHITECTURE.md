# PowerTwin Plugin Architecture

This document describes the plugin behavior implemented in the current
simulation-only application. It does not describe a sandbox or authorize
third-party plugin execution.

## Manifest

The manifest model is defined in
[`plugins/manifest.py`](../plugins/manifest.py). Its required fields are
`plugin_id`, `name` and `category`; `version` and `api_version` default to
`1.0.0` and `0.1.0`. Optional metadata includes `author`, `capabilities` and
`dependencies`. Categories are `BATTERY`, `PCS`, `GRID`, `AUXILIARY`,
`CONTROLLER`, `METER`, `TRANSFORMER`, `SWITCHGEAR` and `GRID_SERVICE`.

For example:

```python
from plugins.manifest import PluginCategory, PluginManifest

manifest = PluginManifest(
    plugin_id="example_battery_v1",
    name="Example Battery",
    category=PluginCategory.BATTERY,
)
```

The registry checks the major API-version component. It does not currently
enforce SemVer syntax, signatures, or a trust flag.

## Plugin interface and activation

[`plugins/base.py`](../plugins/base.py) implements `BasePlugin` as a
`SimulationTask`. Implementations provide a manifest, `validate_config`,
`initialize`, `step_plugin` and `shutdown`; `step` forwards to `step_plugin`.

`PlantTopologyFactory` registers an explicit built-in allow-list: generic
battery and PCS, dummy grid and auxiliary, CATL EnerOne, Tesla Megapack, SMA
Sunny Central, and Sungrow SC5000. A plant's `plugin_id` selects a registered
class. The factory initializes and enables only plugin instances referenced
by the topology. There is no `enabled_plugins` topology setting, directory
scanning, or import from user-provided paths.

Plugins are Python code running in the application process and simulation
scheduler. They are **not** isolated in a process or thread sandbox, and the
platform does not restrict their network or filesystem access. Only the
reviewed built-in plugins are appropriate for the standard application; do
not load untrusted plugin code.

## Fault behavior and limits

When `BasePlugin.execute` sees an exception, it marks the plugin `FAULTED`,
disables it, logs the exception, emits an in-memory `PLUGIN_FAULTED` event
with action `PLUGIN_DISABLED`, and re-raises. The scheduler's configured
error policy then determines whether the simulation run faults or the task is
disabled and execution continues. This behavior is not a certified protection
function, does not safe-park a physical device, and does not provide generic
validation of all plugin outputs for NaN or infinity.

The current implementation does not provide a third-party trust/isolation
model, signed-manifest verification, or a validated safe-state contract.
Those capabilities are **NOT IMPLEMENTED**. Vendor-specific parameters are
illustrative unless explicitly validated against authoritative documentation
or test data; the presence of a vendor plugin does not establish
manufacturer-accurate behavior.
