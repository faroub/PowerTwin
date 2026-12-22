# Local Testing Guide: Simulators and Plant Designer

How to run the full OpenEMS Edge stack locally — Edge + Angular UI + the user-defined
simulators and the Plant Designer — and verify each interface end to end.

Everything below was verified on this machine (Linux, Java 25, Node 22.24.0). All
URLs assume everything runs on `localhost`.

---

## 1. Prerequisites

| Tool    | Requirement | Notes                                                                                                                 |
| :------ | :---------- | :-------------------------------------------------------------------------------------------------------------------- |
| Java    | 25          | `openjdk-25-jre-headless` via apt; `java -version` prints `25.0.5.1`                                                  |
| Node.js | 22.24.0     | System Node (22.22.1) is too old for the Angular CLI. Use `/usr/local/bin/node` (installed under `/opt/node-22.24.0`) |
| Browser | any         | Only needed for the UI steps; the shell-only smoke test (Section 6) needs none                                        |

Prebuilt jars are in `build/`: `openems-edge.jar` and `openems-backend.jar`. Only the
**Edge** jar is needed for the simulator and Plant Designer tests.

> **Node pitfall:** the `node_modules/.bin/ng` and `.bin/tsc` shims are broken in this
> checkout. Always invoke the CLI entry points directly:
>
> ```bash
> node node_modules/@angular/cli/bin/ng.js <command>      # instead of ng <command>
> node node_modules/typescript/lib/tsc.js <args>          # instead of tsc <args>
> ```

---

## 2. Terminal 1 — Start OpenEMS Edge

```bash
java -jar build/openems-edge.jar > /tmp/edge.log 2>&1 &
```

- Felix Web Console: <http://localhost:8080/system/console> — login `admin` / `admin`
- Edge WebSocket API: `ws://localhost:8085` (created in the next step)

> **Configs do not persist.** Components created through the Felix Console are held
> in memory by the OSGi Configuration Admin and are lost when Edge stops. Re-run the
> bootstrap (Section 3) after every Edge restart.
>
> **Known log noise:** Edge prints a repeating `Worker error. NoSuchElementException`
> from `AbstractWorker`. It is pre-existing and harmless — ignore it.

---

## 3. Terminal 2 — Bootstrap the Simulation Pipeline

One command:

```bash
tools/bootstrap-edge-simulator.sh
```

The script creates these components via the Felix Web Console REST API:

| Factory PID                             | ID                      | Key properties                                             |
| :-------------------------------------- | :---------------------- | :--------------------------------------------------------- |
| `Scheduler.AllAlphabetically`           | `scheduler0`            | —                                                          |
| `Controller.Api.Websocket`              | `ctrlApiWebsocket0`     | `port=8085`                                                |
| `Simulator.Datasource.CSV.Predefined`   | `datasource0`           | `source=H0_HOUSEHOLD_SUMMER_WEEKDAY_STANDARD_LOAD_PROFILE` |
| `Simulator.GridMeter.Acting`            | `meter0`                | `datasource.id=datasource0`                                |
| `Simulator.EssSymmetric.Reacting`       | `ess0`                  | `capacity=10000`, `maxApparentPower=10000`                 |
| `Controller.Ess.FixActivePower`         | `ctrlFixActivePower0`   | `ess.id=ess0`, `mode=MANUAL_ON`, `power=-2500`             |
| `Controller.Symmetric.FixReactivePower` | `ctrlFixReactivePower0` | `ess.id=ess0`, `mode=MANUAL_ON`, `power=1000`              |

> **The factory PID is `Simulator.Datasource.CSV.Predefined`, not `Simulator.Datasource.CSV`.**
> The latter does not exist; a create with it silently fails.

Verify all components are ACTIVE:

- Console UI: <http://localhost:8080/system/console/components>
- REST: `curl -u admin:admin http://localhost:8080/system/console/components.json`

### Doing it manually (how the script works)

A factory configuration is created by POSTing to the console's config manager with a
URL-encoded placeholder PID:

```bash
curl -u admin:admin -X POST \
  "http://localhost:8080/system/console/configMgr/__Temporary%20PID%20replaced%20by%20real%20PID%20upon%20save__" \
  --data-urlencode "apply=true" \
  --data-urlencode "factoryPid=Simulator.EssSymmetric.Reacting" \
  --data-urlencode "propertylist=id,enabled,capacity,maxApparentPower" \
  --data-urlencode "id=ess0" \
  --data-urlencode "enabled=true" \
  --data-urlencode "capacity=10000" \
  --data-urlencode "maxApparentPower=10000"
```

- `propertylist` must name every property you are setting (comma-separated).
- A `302` response means success; the `Location` header carries the new PID.

To discover the property names of a factory, GET
`http://localhost:8080/system/console/configMgr/<factoryPid>?post=true&create=1`.

---

## 4. Terminal 3 — Start the UI

```bash
cd ui
node node_modules/@angular/cli/bin/ng.js serve -c openems-edge-dev --host 0.0.0.0
```

- UI: <http://localhost:4200>
- The `openems-edge-dev` configuration points the UI at `ws://<hostname>:8085` —
  the Edge started in Section 2. No Backend is required.
- Login with `admin` / `admin`.

---

## 5. Testing the User-Defined Interfaces

### 5.1 Integrated Angular Simulator

- URL: <http://localhost:4200/simulator> or <http://localhost:4200/device/0/simulator>
- Source: [`ui/src/app/edge/simulator/`](../ui/src/app/edge/simulator)

| Control                     | Transport                                                       | Status                                |
| :-------------------------- | :-------------------------------------------------------------- | :------------------------------------ |
| Active power ($P$) slider   | `updateComponentConfig` on `ctrlFixActivePower0`                | **Works** — ESS setpoint changes live |
| Reactive power ($Q$) slider | `updateComponentConfig` on `ctrlFixReactivePower0`              | **Works**                             |
| Grid Load slider            | `setChannelValue` on `meter0/ActivePower` + `datasource0/Value` | **Rejected by Edge** — see note       |
| Solar PV slider             | `setChannelValue` on `meter1/ActivePower`                       | **Rejected by Edge** — see note       |

> **Known limitation (verified live).** The Grid Load and PV sliders use
> `setChannelValue`, which requires a _WriteChannel_. No simulator component exposes
> one: `meter0/ActivePower` is `READ_ONLY`, `datasource0/Value` is not defined at all,
> and `meter1` (the production meter) is never created by the bootstrap. The Edge
> answers with a JSON-RPC error, which the simulator shows as an error alert. The
> simulated grid load is driven by the CSV load profile chosen for `datasource0`
> instead — to change it, pick another `source` in the component config.
>
> If you want an ESS setpoint via `setChannelValue` (bypassing the fix-power
> controllers), the writable channels on `ess0` are `SetActivePowerEquals`,
> `SetActivePowerLessOrEquals`, `SetReactivePowerEquals`, and their
> `GreaterOrEquals`/`LessOrEquals` variants. The name
> `SetActivePowerEqualsOrLess` **does not exist**.

### 5.2 Standalone HTML/JS Simulator

- Source: [`tools/ui-simulator/index.html`](../tools/ui-simulator/index.html)
- Serve it (a plain `file://` open works too, but a local server avoids
  browser WebSocket restrictions):

  ```bash
  cd tools/ui-simulator
  python3 -m http.server 8090
  ```

- Open <http://localhost:8090> and connect to `ws://localhost:8085`.
- Same protocol as the Angular simulator: the $P$/$Q$ sliders (via
  `updateComponentConfig`) work; the Grid Load and SoC sliders use
  `setChannelValue` on read-only/non-existent channels and are rejected — the
  built-in JSON-RPC terminal shows the server's error responses. This is expected
  with the current Edge simulator components.
- The terminal makes it a good tool for QA and for inspecting the protocol by hand.

### 5.3 Plant Designer

- URL: <http://localhost:4200/device/0/plant-designer>
- The sidebar entry is visible for users with role `INSTALLER` or above (or a
  service user) — `admin` qualifies.
- Source: [`ui/src/app/edge/plant-designer/`](../ui/src/app/edge/plant-designer)
- Reference doc: [`doc/PLANT_DESIGNER.md`](PLANT_DESIGNER.md)

How to exercise it:

1. Drag elements (ESS, meter, controller, …) onto the canvas and connect them.
2. **Deploy** sends one `createComponentConfig` JSON-RPC per element. With the
   pipeline from Section 3, the deployed components actually run on the simulated
   Edge — e.g. a deployed `Controller.Ess.FixActivePower` immediately drives `ess0`.
3. Watch them appear as ACTIVE in
   <http://localhost:8080/system/console/components>.
4. **Rollback** removes exactly the components created by that deploy via
   `deleteComponentConfig`. Deploy again with changed properties to verify
   create-or-update behavior.

> Deploy targets the Edge the UI is connected to (`ws://localhost:8085` in edge-dev
> mode). `getEdgeConfig` — used by some UI pages — is a **Backend-only** JSON-RPC
> method; calling it directly against the Edge fails with "Endpoint not defined".
> None of the three interfaces above needs it.

---

## 6. Shell-Only Smoke Test (No Browser)

A small Node script using the `ws` library already present at `ui/node_modules/ws`
verifies the whole JSON-RPC flow against the running Edge. Save as `/tmp/wscheck.js`
and run with `/usr/local/bin/node`:

```javascript
const WebSocket = require("/home/faroub/dev_projects/Projects/openems/ui/node_modules/ws");
const crypto = require("crypto");
const ws = new WebSocket("ws://localhost:8085");
const pending = new Map();

// Every JSON-RPC message needs a top-level "id"; a missing id makes it a
// notification, which the Edge ignores ("Unhandled Notification" in the log).
function send(method, params) {
  const id = crypto.randomUUID(); // ids must be UUID strings; integers are rejected
  ws.send(JSON.stringify({ jsonrpc: "2.0", id, method, params }));
  return new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
}

// In Edge mode, component-config methods must be wrapped in "edgeRpc".
function sendEdge(method, params) {
  return send("edgeRpc", {
    edgeId: "0",
    payload: { jsonrpc: "2.0", id: crypto.randomUUID(), method, params },
  });
}

ws.on("message", (data) => {
  const msg = JSON.parse(data.toString());
  if (msg.id != null && pending.has(msg.id)) {
    const p = pending.get(msg.id);
    pending.delete(msg.id);
    if (msg.error) p.reject(new Error(JSON.stringify(msg.error)));
    else p.resolve(msg.result);
  }
});

ws.on("open", () => {
  (async () => {
    await send("authenticateWithPassword", { password: "admin" });
    console.log("auth OK");

    // Simulator setpoint flow (same as the P/Q sliders):
    await sendEdge("updateComponentConfig", {
      componentId: "ctrlFixActivePower0",
      properties: [
        { name: "mode", value: "MANUAL_ON" },
        { name: "power", value: -2500 },
        { name: "ess.id", value: "ess0" },
      ],
    });
    console.log("updateComponentConfig OK");

    // Plant Designer deploy flow:
    await sendEdge("createComponentConfig", {
      componentId: "pdTest0",
      factoryPid: "Controller.Debug.Log",
      properties: [
        { name: "id", value: "pdTest0" },
        { name: "enabled", value: "true" },
      ],
    });
    console.log("createComponentConfig OK");
    await sendEdge("deleteComponentConfig", { componentId: "pdTest0" });
    console.log("deleteComponentConfig OK");

    // Direct ESS setpoint (write channels exist on ess0):
    await sendEdge("setChannelValue", {
      componentId: "ess0",
      channelId: "SetActivePowerEquals",
      value: -2500,
    });
    console.log("setChannelValue OK");

    ws.close();
  })().catch((e) => {
    console.error("FAILED:", e.message);
    process.exit(1);
  });
});
```

Expected output: all five steps print `OK`.

---

## 7. Quick Checklist

- [ ] Edge running: <http://localhost:8080/system/console> reachable
- [ ] `tools/bootstrap-edge-simulator.sh` — all components OK, all ACTIVE
- [ ] UI served: <http://localhost:4200> returns the OpenEMS login page
- [ ] Angular simulator: $P$/$Q$ sliders move the ESS; telemetry cards update
- [ ] Standalone simulator: connect to `ws://localhost:8085`; protocol terminal logs
      the exchange
- [ ] Plant Designer: deploy creates components (visible in the Felix console),
      rollback removes them
- [ ] `/tmp/wscheck.js` prints all steps OK

---

## 8. Running the Backend Instead (Optional)

The Backend is **not needed** for any test in this guide — the UI in `openems-edge-dev`
mode talks to the Edge directly. If you want to exercise Backend-only flows:

```bash
java -jar build/openems-backend.jar
```

- Felix console: <http://localhost:8079/system/console> (`admin`/`admin`)
- Edge ↔ Backend WebSocket: port `8083`; UI ↔ Backend WebSocket: port `8082`
- Start the UI with `node node_modules/@angular/cli/bin/ng.js serve -c openems-backend-dev`
