# Plant Designer

The Plant Designer is a standalone OpenEMS UI tool for visually designing energy plants (battery, inverter, PV, meter, controllers, etc.) and deploying the design directly to an OpenEMS Edge as OSGi component configurations via JSON-RPC 2.0 over WebSocket.

It lives entirely under `ui/src/app/edge/plant-designer/` and requires **zero new npm dependencies** — the canvas is a custom inline SVG implementation.

---

## Table of Contents

- [Architecture](#architecture)
- [File Structure](#file-structure)
- [Device Types & Edge Mapping](#device-types--edge-mapping)
- [Usage](#usage)
- [Deployment Flow](#deployment-flow)
- [Testing](#testing)
- [Validation](#validation)
- [i18n](#i18n)
- [Limitations](#limitations)

---

## Architecture

The Plant Designer follows a clean separation of concerns across three layers:

```
┌─────────────────────────────────────────────────────────────┐
│  UI Layer (Angular Components)                              │
│  plant-canvas.component  — SVG canvas, drag-and-drop editor │
└─────────────────────────────────────────────────────────────┘
                              ↓ (calls)
┌─────────────────────────────────────────────────────────────┐
│  Service Layer                                              │
│  plant-design-service   — CRUD, import/export (JSON)        │
│  edge-deploy-service    — PlantDesign → JSON-RPC requests   │
└─────────────────────────────────────────────────────────────┘
                              ↓ (sends via)
┌─────────────────────────────────────────────────────────────┐
│  Transport Layer                                            │
│  Websocket service — JSON-RPC 2.0 over WebSocket to Edge    │
└─────────────────────────────────────────────────────────────┘
                              ↓
                          OpenEMS Edge
                          (OSGi component configs created)
```

### Data Flow

1. **User drags devices** from the palette onto the SVG canvas and draws connections between device ports.
2. **PlantDesignService** holds the reactive design state (`WritableSignal<PlantDesign>`) — every add/remove/update triggers a re-render via Angular signals.
3. **EdgeDeployService.deployRequests(design)** converts the `PlantDesign` into one JSON-RPC request per device that maps to an Edge factory PID (e.g. `Simulator.EssSymmetric.Reacting` for a battery):
   - Component IDs are derived deterministically from the device IDs, so re-deploying a design **updates** the previously created components instead of creating duplicates.
   - Cross-device references (e.g. `ess.id` on a controller pointing to a battery) are resolved to the referenced device's component ID; references to devices without an Edge mapping are rejected before anything is sent.
4. **plant-canvas.component.deployToEdge()** sends each request via `websocket.sendRequest()` and shows toast notifications for success/failure. On failure, the components that were already created are deleted again (rollback).

### Design State Reactivity

`PlantDesignService.currentDesign` is an Angular `WritableSignal`, exposed read-only via the `design` getter. The canvas component binds that same signal, so any service-side change (add device, move node, delete connection) immediately updates the SVG without manual change detection.

---

## File Structure

```
ui/src/app/edge/plant-designer/
├── plant-designer.module.ts          # NgModule + lazy-loaded routes
├── models/
│   └── plant-design.ts               # PlantDesign, PlantDevice, PlantConnection,
│                                     # DeviceType enum, DEVICE_TYPE_REGISTRY, factories
├── services/
│   ├── plant-design-service.ts       # Signal-based CRUD + JSON import/export
│   └── edge-deploy-service.ts        # PlantDesign → JSON-RPC request mapping
└── components/canvas/
    ├── plant-canvas.component.ts     # Canvas controller (drag, connect, deploy)
    ├── plant-canvas.component.html   # SVG canvas + palette + properties panel
    └── plant-canvas.component.scss   # Styles
```

### Routing

| Route                            | Description                                                           |
| -------------------------------- | --------------------------------------------------------------------- |
| `/device/:edgeId/plant-designer` | Plant Designer within an Edge context (mirrors the Simulator pattern) |

A navigation menu entry `MENU.PLANT_DESIGN` ("Plant Designer") appears under the Edge context in the app sidebar. It is visible to users that are at least `INSTALLER` or service users, because deployment modifies Edge component configurations.

---

## Device Types & Edge Mapping

Each device type in `DEVICE_TYPE_REGISTRY` (`plant-design.ts:53`) maps to visual properties and, optionally, an Edge OSGi factory PID:

| Device Type     | Label                  | Edge Factory PID                  | Creates Edge Component? |
| --------------- | ---------------------- | --------------------------------- | ----------------------- |
| `BATTERY`       | Battery (ESS)          | `Simulator.EssSymmetric.Reacting` | ✅ Yes                  |
| `POI`           | POI (Grid Connection)  | `Simulator.GridMeter.Acting`      | ✅ Yes                  |
| `CONTROLLER_L1` | Controller L1 (Plant)  | `Controller.Symmetric.Balancing`  | ✅ Yes                  |
| `CONTROLLER_L2` | Controller L2 (Device) | `Controller.Ess.FixActivePower`   | ✅ Yes                  |
| `INVERTER`      | Inverter               | —                                 | ❌ Visual only          |
| `TRANSFORMER`   | Transformer            | —                                 | ❌ Visual only          |
| `AC_COMBINER`   | AC Combiner            | —                                 | ❌ Visual only          |
| `METER`         | Meter                  | —                                 | ❌ Visual only          |
| `RTU`           | RTU                    | —                                 | ❌ Visual only          |

Devices without a factory PID are visual-only placeholders in the topology — they are rendered on the canvas but produce no JSON-RPC requests on deploy.

### Cross-Device Property Resolution

Controller properties that reference other devices (e.g. `ess.id`, `meter.id`) are resolved during deployment:

- The source device's property value (a device ID like `battery-1`) is looked up in the generated `deviceComponentIds` map.
- The resolved Edge component ID (e.g. `ess0`) replaces the device ID in the deployed properties.
- If the referenced device has no Edge component (no factory PID), `deployRequests` throws so that no broken configuration is written to the Edge. Values that do not reference a device of the design (e.g. an existing external component ID) are passed through unchanged.

This allows a `Controller.Ess.FixActivePower` to reference a specific battery component by its generated ID.

---

## Usage

### Opening the Designer

1. Log into the OpenEMS UI.
2. Select an Edge from the system list.
3. Click **Plant Designer** in the sidebar menu (under the Edge context; requires at least `INSTALLER` role or a service user).
   - Or navigate directly to `/device/:edgeId/plant-designer`.

### Building a Plant

1. **Add devices**: Click a device type button in the left palette (Battery, POI, Controller L1, etc.). A node appears on the canvas; every further device is placed with a small offset so nodes don't stack.
2. **Move devices**: Drag any node by its body to reposition it.
3. **Connect devices**: Click a port circle (top/bottom/left/right) on a device to start a connection, then click a port on another device to complete it. A dashed line is drawn between the two devices.
4. **Edit properties**: Select a device to open the right-side properties panel. Edit vendor, model, and any type-specific properties (e.g. `capacity`, `maxPower`, `targetGridSetpoint`, `mode`, `power`).
5. **Delete**: Click the × button on a device node, or the trash icon in the properties panel.

### Deploying to Edge

1. Click **Deploy to Edge** in the toolbar (disabled when no devices exist).
2. The component:
   - Reads the currently selected Edge via `service.currentEdge()`.
   - Builds JSON-RPC requests via `EdgeDeployService.deployRequests()` (fails upfront if a device reference cannot be resolved).
   - Sends each `createComponentConfig` / `updateComponentConfig` request via WebSocket.
   - On failure, deletes the components that were already created (rollback).
3. A toast notification shows the result:
   - Success: `Plant design deployed to Edge "<edgeId>" (N component(s)).`
   - Failure: `Failed to deploy plant design.` (with console error details)
   - No Edge selected: `No Edge selected. Please select an Edge first.`
   - Unresolved device reference: `The plant design cannot be deployed: a device reference could not be resolved.`

> **Target Edge & restarting the simulation:** Deploy goes to the Edge the UI is
> currently connected to (`service.currentEdge()`) over the UI's WebSocket — in the
> minipc/laptop setup, open the UI via the minipc IP so this is the minipc Edge
> (edgeId `0`). Deployed components are OSGi configs held in memory, so an Edge
> restart (see **Restarting the simulation** in `LOCAL_TESTING.md`) removes them:
> re-run **Deploy to Edge** after re-bootstrapping. Unlike the bootstrap script,
> re-deploying the same design **updates** the existing components (deterministic
> IDs) instead of duplicating them.

### Import / Export

The `PlantDesignService` provides JSON round-tripping:

| Method                   | Purpose                                                     |
| ------------------------ | ----------------------------------------------------------- |
| `exportToJson()`         | Serialize the current design to a formatted JSON string     |
| `importFromJson(json)`   | Parse and validate a JSON design; returns `true` on success |
| `downloadJson(filename)` | Browser download of the design as a `.json` file            |

Example exported design:

```json
{
  "name": "My Solar Plant",
  "description": "10kW PV + 20kWh battery",
  "devices": [
    {
      "id": "battery-1",
      "type": "battery",
      "vendor": "",
      "model": "",
      "x": 150,
      "y": 200,
      "width": 120,
      "height": 80,
      "properties": { "capacity": 10000, "maxPower": 10000 },
      "componentId": null,
      "deployStatus": "idle",
      "deployError": null
    },
    {
      "id": "poi-1",
      "type": "poi",
      "vendor": "",
      "model": "",
      "x": 400,
      "y": 200,
      "width": 120,
      "height": 80,
      "properties": {},
      "componentId": null,
      "deployStatus": "idle",
      "deployError": null
    }
  ],
  "connections": [
    {
      "id": "conn-1",
      "sourceDeviceId": "battery-1",
      "targetDeviceId": "poi-1",
      "label": ""
    }
  ],
  "createdAt": "2026-12-20T...",
  "updatedAt": "2026-12-20T..."
}
```

---

## Deployment Flow (Detailed)

```
User clicks "Deploy to Edge"
        │
        ▼
service.getCurrentEdge() ─────────→ Edge or null
        │                              │
        │ (null)                       │ (Edge found)
        ▼                              ▼
  toast "No Edge selected"   EdgeDeployService.deployRequests(design)
        │                              │
        │                              ▼
        │                    One request per mapped device
        │                    (create, or update for already-deployed devices)
        │                              │
        ▼                              ▼
  (stop)                   For each request:
                           await websocket.sendRequest(req)
                           │                         │
                           │ (success)               │ (error)
                           ▼                         ▼
                     Next request          rollback deletes already created components
                           │                     │
                           ▼                     ▼
                     All done → toast "Deployed to Edge ... (N components)"   toast "Failed to deploy"
```

### JSON-RPC Request Shapes

**Create component:**

```json
{
  "jsonrpc": "2.0",
  "id": "<uuid>",
  "method": "createComponentConfig",
  "params": {
    "factoryPid": "Simulator.EssSymmetric.Reacting",
    "properties": [
      { "name": "id", "value": "ess0" },
      { "name": "capacity", "value": 10000 },
      { "name": "maxPower", "value": 10000 }
    ]
  }
}
```

**Update component** (sent when re-deploying a design whose device already has an Edge component from a previous deployment):

```json
{
  "jsonrpc": "2.0",
  "id": "<uuid>",
  "method": "updateComponentConfig",
  "params": {
    "componentId": "ctrlFixActivePower0",
    "properties": [
      { "name": "mode", "value": "MANUAL_ON" },
      { "name": "power", "value": -2500 },
      { "name": "ess.id", "value": "ess0" }
    ]
  }
}
```

**Delete component:**

```json
{
  "jsonrpc": "2.0",
  "id": "<uuid>",
  "method": "deleteComponentConfig",
  "params": {
    "componentId": "ess0"
  }
}
```

---

## Testing

### Unit Tests (Recommended Pattern)

Following the project's UI test conventions (see `.github/skills/oe-ui-test/SKILL.md`), place spec files next to the implementation:

```
ui/src/app/edge/plant-designer/
├── services/
│   ├── plant-design-service.spec.ts
│   └── edge-deploy-service.spec.ts
└── components/canvas/
    └── plant-canvas.component.spec.ts
```

### What to Test

**PlantDesignService:**

- `addDevice` / `removeDevice` / `updateDevice` — devices array updates immutably, `updatedAt` changes
- `addConnection` / `removeConnection` — connections array updates, orphaned connections removed on device delete
- `exportToJson` / `importFromJson` / `downloadJson` — JSON round-trip fidelity
- `getDesign` returns current signal value

**EdgeDeployService:**

- `deployRequests(design)` — produces one request per mapped device (create for new devices, update for devices that already have a component ID)
- Factory PID mapping — battery → `Simulator.EssSymmetric.Reacting`, POI → `Simulator.GridMeter.Acting`, etc.
- Cross-device reference resolution — `ess.id` on controller L2 resolves to generated battery component ID; unresolved references throw
- `rollbackRequests(componentIds)` / `deleteRequest(componentId)` — produce `deleteComponentConfig` requests

**PlantCanvasComponent:**

- Drag updates device x/y coordinates
- Port click sets `isConnecting` and draws in-progress line
- Completing a connection adds to `design.connections`
- `deployToEdge()` calls `websocket.sendRequest` for each deploy request
- Deploy button disabled when `design().devices.length === 0`

### Running Tests

Karma tests require a Chromium binary and Node ≥ 22.22.3 (the Angular CLI hard-checks the version). One-time setup on this machine, done once and persistent:

- Chromium installed via snap: `sudo snap install chromium` → `/snap/bin/chromium` (auto-updated)
- Node v22.24.0 installed under `/opt/node-22.24.0` with symlinks in `/usr/local/bin` (the apt `nodejs` 22.22.1 stays untouched)
- `export CHROME_BIN=/snap/bin/chromium` added to `~/.bashrc` (interactive shells only; export it explicitly in non-interactive/CI shells)

```bash
# From ui/ — npm test works directly once CHROME_BIN is set
npm test -- --no-watch --no-progress --browsers=ChromeHeadlessCI

# Or invoke the CLI explicitly (the node_modules/.bin/ng shim is broken)
node node_modules/@angular/cli/bin/ng.js test --no-watch --no-progress --browsers=ChromeHeadlessCI

# Or target a specific spec set
node node_modules/@angular/cli/bin/ng.js test --include='**/plant-designer/**/*.spec.ts' --no-watch --no-progress --browsers=ChromeHeadlessCI
```

Result: all 117 plant-designer specs pass; the full UI suite (877 specs) also passes.

### Running Lint

```bash
# From ui/
npm run lint            # ng lint + lint:i18n
npm run lint:i18n       # translation key validation only
```

In this environment, `ng lint` is unavailable; use ESLint directly on the TypeScript files:

```bash
node node_modules/eslint/bin/eslint.js "src/app/edge/plant-designer/**/*.ts"
```

---

## Validation

| Check                | Tool                                                                                           | Status                                                             |
| -------------------- | ---------------------------------------------------------------------------------------------- | ------------------------------------------------------------------ |
| Code formatting      | Prettier (`prettier --check`)                                                                  | ✅ Pass                                                            |
| TypeScript lint      | ESLint                                                                                         | ✅ Pass (0 errors)                                                 |
| Translation keys     | `lint:i18n`                                                                                    | ✅ Pass                                                            |
| TypeScript compile   | `node node_modules/typescript/lib/tsc.js --noEmit -p tsconfig.app.json` / `tsconfig.spec.json` | ✅ Pass                                                            |
| AOT template compile | `ngc -p tsconfig.app.json` (and with `strictTemplates: true` on the plant-designer files)      | ✅ Pass                                                            |
| Unit tests           | Karma + headless Chrome (see above)                                                            | ✅ Pass — 117 plant-designer specs, 877 specs in the full UI suite |

Notes:

- The `node_modules/.bin/tsc` and `.bin/ng` shims are broken in this environment; run the underlying tools directly (`node node_modules/typescript/lib/tsc.js`, `node node_modules/@angular/cli/bin/ng.js`).
- Running the specs caught one real production bug that static checks missed: `viewChild("canvasSvg")` returns an `ElementRef`, not the `SVGSVGElement` — the context-menu coordinate conversion now reads `.nativeElement`.

---

## i18n

Translation keys were added to all 9 language files (`src/assets/i18n/{cs,de,en,es,fr,ja,lt,nl,sv}.json`):

```
PLANT_DESIGN.TITLE                      → "Plant Designer"
PLANT_DESIGN.DEPLOY_TO_EDGE             → "Deploy to Edge"
PLANT_DESIGN.DEPLOYING                  → "Deploying..."
PLANT_DESIGN.DEPLOYED                   → "Deployed"
PLANT_DESIGN.DEVICES                    → "Devices"
PLANT_DESIGN.NO_EDGE_SELECTED           → "No Edge selected. Please select an Edge first."
PLANT_DESIGN.DEPLOY_FAILED              → "Failed to deploy plant design."
PLANT_DESIGN.DEPLOY_FAILED_ROLLED_BACK  → "Deployment failed and was rolled back."
PLANT_DESIGN.DEPLOY_ROLLBACK_INCOMPLETE → "Deployment failed. Rollback incomplete: some components could not be deleted."
PLANT_DESIGN.DEPLOY_INVALID_REFERENCE   → "The plant design cannot be deployed: a device reference could not be resolved."
PLANT_DESIGN.DEPLOY_SUCCESS             → 'Plant design deployed to Edge "{{edgeId}}" ({{count}} component(s)).'
PLANT_DESIGN.PROPERTIES                 → "Properties"
PLANT_DESIGN.TYPE                       → "Type"
PLANT_DESIGN.VENDOR                     → "Vendor"
PLANT_DESIGN.MODEL                      → "Model"
PLANT_DESIGN.POSITION                   → "Position"
PLANT_DESIGN.EDIT_CONNECTION_LABEL      → "Connection Label"
PLANT_DESIGN.CONNECTION_LABEL_PLACEHOLDER → "Label"
PLANT_DESIGN.DELETE_DEVICE              → "Delete Device"
PLANT_DESIGN.DELETE_CONFIRM_TITLE       → "Delete Device"
PLANT_DESIGN.DELETE_CONFIRM_MESSAGE     → "Are you sure you want to delete this device?"
PLANT_DESIGN.CANCEL                     → "Cancel"
PLANT_DESIGN.DELETE                     → "Delete"
PLANT_DESIGN.SAVE                       → "Save"
PLANT_DESIGN.SELECT_ALL                 → "Select All"
PLANT_DESIGN.SELECT_NONE                → "Select None"
PLANT_DESIGN.ERROR_INVALID_NUMBER       → "Please enter a valid number"
MENU.PLANT_DESIGN                       → "Plant Designer"
```

Keys use `UPPER_SNAKE_CASE` and are validated by `lint:i18n`. The `DEPLOY_SUCCESS` key uses Angular `translate.instant` interpolation with `{{edgeId}}` and `{{count}}`. Only English values are filled in; the other language files contain English copies as placeholders until translations are provided.

---

## Limitations

- **No persistent storage**: Designs exist only in browser memory. Use Export/Download JSON to save, and Import to reload. No backend persistence is implemented.
- **Visual-only device types**: Inverter, Transformer, AC Combiner, Meter, and RTU render on the canvas but generate no Edge components on deploy.
- **Single Edge deployment**: Deploys to the currently selected Edge only. No multi-Edge or group deployment.
- **No connection validation**: Connections can be drawn between any two devices regardless of type compatibility (e.g. battery → transformer). Semantic validation is left to the Edge configuration layer.
- **No undo/redo**: Design mutations are immediate; there is no history stack.
- **Canvas size fixed**: SVG is 1200×800 with a grid background; the viewport scrolls but the canvas does not auto-expand.
- **Position sync**: Dragging updates `designService` on every `mousemove` event (no debouncing).
- **Edge-side components are in-memory**: Deployed plant components are OSGi configs held in memory by the Edge, so they are lost when the Edge restarts — re-deploy the design after restarting the simulation (see `LOCAL_TESTING.md` → Restarting the simulation).

---

## Future Enhancements

- Persist designs to backend (Edge or Backend API) with CRUD endpoints
- Add connection type validation (e.g. battery must connect to meter or POI, not inverter → transformer)
- Add undo/redo stack
- Auto-expand canvas or support zoom/pan
- Add device templates / presets (common plant configurations)
- Visual feedback during deploy (loading spinner, per-device status indicators)
