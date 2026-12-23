# OpenEMS & Dual UI Simulators Complete Guide

This comprehensive guide details how to use **OpenEMS (Edge, Backend, UI)** and operate the **two user simulators** created to dynamically simulate active power ($P$), reactive power ($Q$), grid load, solar PV generation, and battery State of Charge (SoC).

> For a verified step-by-step local setup (Edge + UI + simulators + Plant Designer), see
> **[Local Testing Guide](LOCAL_TESTING.md)**.

---

## 1. Introduction to OpenEMS Architecture

OpenEMS is a modular energy management system structured into three main layers:

```
+---------------------------------------------------------------------------------+
|                                 OpenEMS UI                                      |
|                       (Angular 22 / Ionic 8 / TypeScript)                       |
|        Real-time web frontend & mobile apps for monitoring & control           |
+-----------------------------------+---------------------------------------------+
                                    | WebSockets (JSON-RPC 2.0)
                                    v
+---------------------------------------------------------------------------------+
|                               OpenEMS Backend                                   |
|                         (Java 25 / OSGi / Jetty 12)                             |
|       Aggregates decentralized Edge nodes, manages metadata, timedata,          |
|                       alerting & B2B REST/WebSocket APIs                        |
+-----------------------------------+---------------------------------------------+
                                    | WebSockets / MQTT
                                    v
+---------------------------------------------------------------------------------+
|                                 OpenEMS Edge                                    |
|                        (Java 25 / OSGi / Embedded)                              |
|   Runs on-site on low-power computers (1GB RAM, 2 cores). Executes real-time   |
|   control algorithms, communicates with meters, batteries, inverters via Modbus |
+---------------------------------------------------------------------------------+
```

### Key Core Concepts

- **OSGi Component Model**: Modularity with `@Component`, `@Activate`, and `@Reference`.
- **Channels**: Standardized data points for telemetry and control (`ChannelId`, `ChannelUtils.setValue(...)`).
- **Natures**: Interfaces defining device capabilities (`ManagedSymmetricEss`, `ElectricityMeter`, `Evcs`, etc.).
- **Cycle Engine**: Synchronous PLC-like 1000 ms execution loops (Topological Scheduler -> Read -> Calculate -> Write -> Timedata).

---

## 2. Building & Running OpenEMS

### Prerequisites

- **Java 25**: OpenJDK / Eclipse Temurin 25 runtime.
- **Node.js**: Node v22+ and npm 10+.

### Step 1: Build OpenEMS Edge and Backend

From the root repository folder, build the Fat-JAR executables:

```bash
# Build all components
./gradlew buildComponents

# Build Edge Fat-JAR executable (build/openems-edge.jar)
./gradlew buildEdge

# Build Backend Fat-JAR executable (build/openems-backend.jar)
./gradlew buildBackend

# Verify code style and run tests (recommended before committing)
./gradlew checkstyleAll
./gradlew :io.openems.edge.controller.ess.balancing:test
```

### Step 2: Run OpenEMS Edge

```bash
java -jar build/openems-edge.jar
```

- **Felix Web Console**: `http://localhost:8080/system/console/configMgr`
- **Default Credentials**: Username: `admin` | Password: `admin`
- **WebSocket Server**: `ws://localhost:8085` (Controller Api Websocket)

### Step 3: Run OpenEMS Backend

```bash
java -jar build/openems-backend.jar
```

- **Felix Web Console**: `http://localhost:8079/system/console/configMgr`
- **Default Credentials**: Username: `admin` | Password: `admin`
- **Edge Manager WebSocket Port**: `8083` (Backend ↔ Edge communication)
- **UI WebSocket Port**: `8082` (Backend ↔ UI communication)

---

## 3. Configuring OpenEMS Edge Simulation Pipeline

To set up the simulated battery, grid meter, load profile, and setpoint controllers on OpenEMS Edge via Felix Web Console (`http://localhost:8080/system/console/configMgr`).

> **Shortcut:** `tools/bootstrap-edge-simulator.sh` creates the required components
> (1 and 3–8) in one step via the console's REST API. The optional 2, 9 and 10 are
> not needed for local testing.

1. **Scheduler All Alphabetically** (`Scheduler.AllAlphabetically`):
   - ID: `scheduler0` | Enabled: `true`
2. **Controller Debug Log** (`Controller.Debug.Log`):
   - ID: `ctrlDebugLog0` | Enabled: `true`
3. **Controller Api Websocket** (`Controller.Api.Websocket`):
   - ID: `ctrlApiWebsocket0` | Port: `8085`
4. **Simulator Datasource CSV Predefined** (`Simulator.Datasource.CSV.Predefined`):
   - ID: `datasource0` | Source: `H0_HOUSEHOLD_SUMMER_WEEKDAY_STANDARD_LOAD_PROFILE`
5. **Simulator GridMeter Acting** (`Simulator.GridMeter.Acting`):
   - ID: `meter0` | Datasource-ID: `datasource0`
6. **Simulator EssSymmetric Reacting** (`Simulator.EssSymmetric.Reacting`):
   - ID: `ess0` | Capacity: `10000 Wh` | Max Power: `10000 W`
7. **Controller Ess Fix Active Power** (`Controller.Ess.FixActivePower`):
   - ID: `ctrlFixActivePower0` | Ess-ID: `ess0` | Mode: `MANUAL_ON` | Power: `-2500` W
8. **Controller Fix Reactive Power Symmetric** (`Controller.Symmetric.FixReactivePower`):
   - ID: `ctrlFixReactivePower0` | Ess-ID: `ess0` | Mode: `MANUAL_ON` | Power: `1000` var
9. **Controller Ess Balancing** (`Controller.Symmetric.Balancing`) — _Alternative to Fix Active Power_:
   - ID: `ctrlBalancing0` | Ess-ID: `ess0` | Grid-Meter-ID: `meter0` | Target Grid Setpoint: `0` W
10. **Controller Api Backend** (`Controller.Api.Backend`):

- ID: `ctrlBackend0` | URI: `ws://localhost:8083` | Apikey: `owner`

---

## 4. Simulator 1: Standalone HTML5 / JavaScript Web Simulator (Option B)

### Location

[`tools/ui-simulator/index.html`](/home/faroub/dev_projects/Projects/openems/tools/ui-simulator/index.html)

### How to Open & Run

Double-click [`index.html`](/home/faroub/dev_projects/Projects/openems/tools/ui-simulator/index.html) or serve it locally:

```bash
cd tools/ui-simulator
python3 -m http.server 8090
```

Open **`http://localhost:8090`** or file URL in any browser.

### Features

- **Active Power ($P$) Setpoint**: Slider from `-10 kW` (Charge) to `+10 kW` (Discharge).
- **Reactive Power ($Q$) Setpoint**: Slider from `-5 kvar` (Inductive) to `+5 kvar` (Capacitive).
- **Grid Load**: Slider (`0 W` to `15 kW`).
- **Solar PV Generation**: Slider (`0 W` to `15 kW`).
- **Battery SoC**: Slider (`0%` to `100%`).
- **Presets**: Max Charge, Max Discharge, Peak Shaving, Solar Peak, Off-Grid.
- **WebSocket Protocol Terminal**: Real-time log of sent JSON-RPC requests and received responses.

---

## 5. Simulator 2: Integrated Angular Component in OpenEMS UI (Option A)

### Location

[`ui/src/app/edge/simulator/`](/home/faroub/dev_projects/Projects/openems/ui/src/app/edge/simulator/)

### How to Build & Serve

From the `ui/` directory:

```bash
cd ui
node node_modules/@angular/cli/bin/ng.js serve -c openems-edge-dev
```

(The `node_modules/.bin/ng` shim is broken in this checkout — invoke the CLI entry
point directly as shown. See `doc/LOCAL_TESTING.md` for the full local setup.)

### Accessing the Integrated Simulator

Open your browser and navigate to:

- **`http://localhost:4200/simulator`** OR
- **`http://localhost:4200/device/0/simulator`**

### Features

- **Native Ionic & Angular 22 Signals UI**: Fully integrated with OpenEMS Angular frontend.
- **Interactive Controls**: Sliders for Active Power ($P$), Reactive Power ($Q$), Grid Load, Solar PV, and Battery SoC.
- **Live Telemetry Cards**: Real-time ESS Active/Reactive Power, SoC, Grid Power, and Consumption.
- **Scenario Presets**: One-touch preset scenario triggers.

---

## 6. JSON-RPC Protocol Reference for Simulation Setpoints

### 1. Active Power Setpoint ($P$)

```json
{
  "jsonrpc": "2.0",
  "id": 1,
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

### 2. Reactive Power Setpoint ($Q$)

```json
{
  "jsonrpc": "2.0",
  "id": 2,
  "method": "updateComponentConfig",
  "params": {
    "componentId": "ctrlFixReactivePower0",
    "properties": [
      { "name": "mode", "value": "MANUAL_ON" },
      { "name": "power", "value": 1000 },
      { "name": "ess.id", "value": "ess0" }
    ]
  }
}
```

### 3. Direct Channel Overrides (`setChannelValue`)

> **Verified limitation:** with the simulator components above, `setChannelValue`
> works **only on write channels**. `meter0/ActivePower` is read-only and
> `datasource0/Value` does not exist, so those writes are rejected by the Edge.
> The ESS does expose write channels — e.g. `SetActivePowerEquals`:

```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "method": "setChannelValue",
  "params": {
    "componentId": "ess0",
    "channelId": "SetActivePowerEquals",
    "value": -2500
  }
}
```

Other writable ESS channels: `SetActivePowerLessOrEquals`,
`SetActivePowerGreaterOrEquals`, `SetReactivePowerEquals`,
`SetReactivePowerLessOrEquals`, `SetReactivePowerGreaterOrEquals`. The name
`SetActivePowerEqualsOrLess` does not exist.

---

## 7. Summary Table

| Feature                       | Standalone Web Simulator (Option B)                                                                                                  | Integrated Angular UI Simulator (Option A)                                                            |
| :---------------------------- | :----------------------------------------------------------------------------------------------------------------------------------- | :---------------------------------------------------------------------------------------------------- |
| **Path**                      | [`tools/ui-simulator/index.html`](/home/faroub/dev_projects/Projects/openems/tools/ui-simulator/index.html)                          | [`ui/src/app/edge/simulator/`](/home/faroub/dev_projects/Projects/openems/ui/src/app/edge/simulator/) |
| **Technology**                | HTML5, Modern CSS, Vanilla JS                                                                                                        | Angular 22, Ionic 8, TypeScript                                                                       |
| **Dependencies**              | None (Runs directly in browser)                                                                                                      | OpenEMS UI (`npm start` / `ng serve`)                                                                 |
| **Best For**                  | QA engineers, automated testing, external HIL                                                                                        | In-app user control, Angular developers                                                               |
| **Route / URL**               | `file:///path/to/tools/ui-simulator/index.html`                                                                                      | `http://localhost:4200/simulator` or `http://localhost:4200/device/0/simulator`                       |
| **WebSocket Target**          | Edge (`:8085`) or Backend (`:8082`)                                                                                                  | Backend (`:8082`) via Angular services                                                                |
| **Connection Status**         | WebSocket connected/disconnected badge                                                                                               | Connection status badge + Edge/Websocket state                                                        |
| **JSON-RPC Log**              | Real-time protocol terminal                                                                                                          | Real-time JSON-RPC request/response log                                                               |
| **Error Handling**            | Logged to terminal                                                                                                                   | Error alert + auto-clearing error messages                                                            |
| **Telemetry**                 | P, Q, SoC, Grid, Consumption                                                                                                         | P, Q, SoC, Grid, Consumption + System State                                                           |
| **Presets**                   | Max Charge, Max Discharge, Peak Shaving, Solar Peak, Off-Grid                                                                        | + Reset Defaults                                                                                      |
| **datasource0 Value Channel** | Sent to `meter0` and `datasource0` — rejected by Edge (read-only/undefined channel); grid load follows the `datasource0` CSV profile | Sent to `meter0` and `datasource0` — same rejection; see `doc/LOCAL_TESTING.md`                       |
