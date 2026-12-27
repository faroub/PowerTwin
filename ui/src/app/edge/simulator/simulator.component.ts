import { ChangeDetectionStrategy, Component, effect, inject, OnDestroy, OnInit, signal, WritableSignal, } from "@angular/core";
import { LiveDataService } from "src/app/edge/live/livedataservice";
import { SetChannelValueRequest } from "src/app/shared/jsonrpc/request/setChannelValueRequest";
import { UpdateComponentConfigRequest } from "src/app/shared/jsonrpc/request/updateComponentConfigRequest";
import { Service } from "src/app/shared/service/service";
import { Websocket } from "src/app/shared/service/websocket";
import { ChannelAddress, Edge } from "src/app/shared/shared";
import { States } from "src/app/shared/states/states";

interface TelemetryState {
    essActivePower: number;
    essReactivePower: number;
    batterySoc: number;
    gridActivePower: number;
    consumptionActivePower: number;
    systemState: string;
}

interface JsonRpcLogEntry {
    readonly time: string;
    readonly direction: "sent" | "recv";
    readonly method: string;
    readonly payload: unknown;
}

interface ConnectionStatus {
    readonly connected: boolean;
    readonly connecting: boolean;
    readonly label: string;
    readonly color: string;
}

@Component({
    selector: "app-simulator",
    templateUrl: "./simulator.component.html",
    styleUrls: ["./simulator.component.scss"],
    changeDetection: ChangeDetectionStrategy.OnPush,
    standalone: false,
})
export class SimulatorComponent implements OnInit, OnDestroy {
    // Setpoint & Control Signals
    public readonly activePower: WritableSignal<number> = signal(-2500);
    public readonly reactivePower: WritableSignal<number> = signal(1000);
    public readonly gridLoad: WritableSignal<number> = signal(3500);
    public readonly pvPower: WritableSignal<number> = signal(4000);
    public readonly batterySocOverride: WritableSignal<number> = signal(50);

    // Live Telemetry Signals
    public readonly telemetry: WritableSignal<TelemetryState> = signal({
        essActivePower: 0,
        essReactivePower: 0,
        batterySoc: 50,
        gridActivePower: 0,
        consumptionActivePower: 0,
        systemState: "—",
    });

    // Connection Status
    public readonly connectionStatus: WritableSignal<ConnectionStatus> = signal({
        connected: false,
        connecting: false,
        label: "Disconnected",
        color: "danger",
    });

    // JSON-RPC Log
    public readonly jsonRpcLog: WritableSignal<JsonRpcLogEntry[]> = signal([]);

    // Error State
    public readonly error: WritableSignal<string | null> = signal(null);

    private readonly liveDataService: LiveDataService = inject(LiveDataService);
    private readonly service: Service = inject(Service);
    private readonly websocket: Websocket = inject(Websocket);

    private edge: Edge | null = null;
    private telemetryEffectRef: ReturnType<typeof effect> | null = null;
    private connectionEffectRef: ReturnType<typeof effect> | null = null;

    public constructor() {
        this.connectionEffectRef = effect(() => {
            const state = this.websocket.state();
            const connected = States.isAtLeast(state, States.AUTHENTICATED);
            const connecting = state === States.WEBSOCKET_CONNECTING || state === States.AUTHENTICATING;

            let label = "Disconnected";
            let color = "danger";
            if (connected) {
                label = "Connected";
                color = "success";
            } else if (connecting) {
                label = "Connecting…";
                color = "warning";
            }

            this.connectionStatus.set({
                connected,
                connecting,
                label,
                color,
            });
        });

        this.telemetryEffectRef = effect(() => {
            const currentData = this.liveDataService.currentValue();
            const allComponents = currentData.allComponents;

            this.telemetry.update((current) => ({
                ...current,
                essActivePower: allComponents["_sum/EssActivePower"] ?? current.essActivePower,
                essReactivePower: allComponents["_sum/EssReactivePower"] ?? current.essReactivePower,
                batterySoc: allComponents["_sum/EssSoc"] ?? current.batterySoc,
                gridActivePower: allComponents["_sum/GridActivePower"] ?? current.gridActivePower,
                consumptionActivePower: allComponents["_sum/ConsumptionActivePower"] ?? current.consumptionActivePower,
                systemState: allComponents["_sum/State"] ?? current.systemState,
            }));
        });
    }

    private readonly channelsToSubscribe: ChannelAddress[] = [
        ChannelAddress.fromString("_sum/EssActivePower"),
        ChannelAddress.fromString("_sum/EssReactivePower"),
        ChannelAddress.fromString("_sum/EssSoc"),
        ChannelAddress.fromString("_sum/GridActivePower"),
        ChannelAddress.fromString("_sum/ConsumptionActivePower"),
        ChannelAddress.fromString("_sum/State"),
    ];

    public ngOnInit(): void {
        this.service.getCurrentEdge().then((edge) => {
            if (edge) {
                this.edge = edge;
                this.liveDataService.subscribeChannels(this.channelsToSubscribe, edge, "simulator");
            }
        });
    }

    public ngOnDestroy(): void {
        this.liveDataService.unsubscribeFromChannels(this.channelsToSubscribe);
        this.connectionEffectRef?.destroy();
        this.telemetryEffectRef?.destroy();
    }

    /** Active Power P Setpoint (-10,000 W to +10,000 W) */
    public onActivePowerChange(event: CustomEvent): void {
        const val = Number(event.detail.value);
        this.activePower.set(val);
        this.sendActivePowerConfig(val).catch((err) => this.setError(String(err)));
    }

    /** Reactive Power Q Setpoint (-5,000 var to +5,000 var) */
    public onReactivePowerChange(event: CustomEvent): void {
        const val = Number(event.detail.value);
        this.reactivePower.set(val);
        this.sendReactivePowerConfig(val).catch((err) => this.setError(String(err)));
    }

    /** Simulated Household Grid Load */
    public onGridLoadChange(event: CustomEvent): void {
        const val = Number(event.detail.value);
        this.gridLoad.set(val);
        this.sendGridLoadChannel(val).catch((err) => this.setError(String(err)));
    }

    /** Simulated Solar PV Generation */
    public onPvPowerChange(event: CustomEvent): void {
        const val = Number(event.detail.value);
        this.pvPower.set(val);
        this.sendPvPowerChannel(val).catch((err) => this.setError(String(err)));
    }

    /** Battery SoC Direct Override */
    public onBatterySocChange(event: CustomEvent): void {
        const val = Number(event.detail.value);
        this.batterySocOverride.set(val);
        const request = new SetChannelValueRequest({
            componentId: "ess0",
            channelId: "Soc",
            value: val,
        });
        this.websocket.sendRequest(request).catch((err) => this.setError(String(err)));
    }

    /** Presets */
    public applyPreset(presetName: string): void {
        switch (presetName) {
            case "max_charge":
                this.activePower.set(-10000);
                this.reactivePower.set(0);
                this.sendActivePowerConfig(-10000).catch((err) => this.setError(String(err)));
                this.sendReactivePowerConfig(0).catch((err) => this.setError(String(err)));
                break;
            case "max_discharge":
                this.activePower.set(10000);
                this.reactivePower.set(0);
                this.sendActivePowerConfig(10000).catch((err) => this.setError(String(err)));
                this.sendReactivePowerConfig(0).catch((err) => this.setError(String(err)));
                break;
            case "peak_shaving":
                this.activePower.set(5000);
                this.gridLoad.set(12000);
                this.sendActivePowerConfig(5000).catch((err) => this.setError(String(err)));
                this.sendGridLoadChannel(12000).catch((err) => this.setError(String(err)));
                break;
            case "solar_peak":
                this.pvPower.set(10000);
                this.sendPvPowerChannel(10000).catch((err) => this.setError(String(err)));
                break;
            case "off_grid":
                this.activePower.set(0);
                this.gridLoad.set(0);
                this.sendActivePowerConfig(0).catch((err) => this.setError(String(err)));
                this.sendGridLoadChannel(0).catch((err) => this.setError(String(err)));
                break;
            case "reset":
                this.resetToDefaults();
                break;
        }
    }

    /** Reset all setpoints to default values */
    public resetToDefaults(): void {
        this.activePower.set(-2500);
        this.reactivePower.set(1000);
        this.gridLoad.set(3500);
        this.pvPower.set(4000);
        this.batterySocOverride.set(50);
        this.sendActivePowerConfig(-2500).catch((err) => this.setError(String(err)));
        this.sendReactivePowerConfig(1000).catch((err) => this.setError(String(err)));
        this.sendGridLoadChannel(3500).catch((err) => this.setError(String(err)));
        this.sendPvPowerChannel(4000).catch((err) => this.setError(String(err)));
        const request = new SetChannelValueRequest({
            componentId: "ess0",
            channelId: "Soc",
            value: 50,
        });
        this.websocket.sendRequest(request).catch((err) => this.setError(String(err)));
    }

    private setError(message: string): void {
        this.error.set(message);
        setTimeout(() => this.error.set(null), 5000);
    }

    private logRequest(method: string, payload: unknown, direction: "sent" | "recv" = "sent"): void {
        const entry: JsonRpcLogEntry = {
            time: new Date().toLocaleTimeString(),
            direction,
            method,
            payload,
        };
        this.jsonRpcLog.update((log) => [entry, ...log].slice(0, 100));
    }

    private sendActivePowerConfig(val: number): Promise<void> {
        const properties = [
            { name: "mode", value: "MANUAL_ON" },
            { name: "power", value: val },
            { name: "ess.id", value: "ess0" },
        ];
        const request = new UpdateComponentConfigRequest({
            componentId: "ctrlFixActivePower0",
            properties,
        });
        this.logRequest("updateComponentConfig", {
            componentId: "ctrlFixActivePower0",
            properties,
        });
        return this.websocket.sendRequest(request).then(() => {
            this.error.set(null);
        });
    }

    private sendReactivePowerConfig(val: number): Promise<void> {
        const properties = [
            { name: "mode", value: "MANUAL_ON" },
            { name: "power", value: val },
            { name: "ess.id", value: "ess0" },
        ];
        const request = new UpdateComponentConfigRequest({
            componentId: "ctrlFixReactivePower0",
            properties,
        });
        this.logRequest("updateComponentConfig", {
            componentId: "ctrlFixReactivePower0",
            properties,
        });
        return this.websocket.sendRequest(request).then(() => {
            this.error.set(null);
        });
    }

    private sendGridLoadChannel(val: number): Promise<void> {
        const meterRequest = new SetChannelValueRequest({
            componentId: "meter0",
            channelId: "ActivePower",
            value: val,
        });
        const datasourceRequest = new SetChannelValueRequest({
            componentId: "datasource0",
            channelId: "Value",
            value: val,
        });
        this.logRequest("setChannelValue", {
            componentId: "meter0",
            channelId: "ActivePower",
            value: val,
        });
        this.logRequest("setChannelValue", {
            componentId: "datasource0",
            channelId: "Value",
            value: val,
        });
        return this.websocket
            .sendRequest(meterRequest)
            .then(() => this.websocket.sendRequest(datasourceRequest))
            .then(() => {
                this.error.set(null);
            });
    }

    private sendPvPowerChannel(val: number): Promise<void> {
        const request = new SetChannelValueRequest({
            componentId: "meter1",
            channelId: "ActivePower",
            value: val,
        });
        this.logRequest("setChannelValue", {
            componentId: "meter1",
            channelId: "ActivePower",
            value: val,
        });
        return this.websocket.sendRequest(request).then(() => {
            this.error.set(null);
        });
    }
}
