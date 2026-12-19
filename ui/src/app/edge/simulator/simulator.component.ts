import { ChangeDetectionStrategy, Component, inject, OnDestroy, OnInit, signal, WritableSignal } from "@angular/core";
import { LiveDataService } from "src/app/edge/live/livedataservice";
import { SetChannelValueRequest } from "src/app/shared/jsonrpc/request/setChannelValueRequest";
import { UpdateComponentConfigRequest } from "src/app/shared/jsonrpc/request/updateComponentConfigRequest";
import { Service } from "src/app/shared/service/service";
import { Websocket } from "src/app/shared/service/websocket";
import { ChannelAddress, Edge } from "src/app/shared/shared";

interface TelemetryState {
    essActivePower: number;
    essReactivePower: number;
    batterySoc: number;
    gridActivePower: number;
    consumptionActivePower: number;
}

@Component({
    selector: "app-simulator",
    templateUrl: "./simulator.component.html",
    styleUrls: ["./simulator.component.scss"],
    changeDetection: ChangeDetectionStrategy.OnPush,
    standalone: false,
})
export class SimulatorComponent implements OnInit, OnDestroy {
    private readonly liveDataService: LiveDataService = inject(LiveDataService);
    private readonly service: Service = inject(Service);
    private readonly websocket: Websocket = inject(Websocket);

    private edge: Edge | null = null;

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
    });

    private readonly channelsToSubscribe: ChannelAddress[] = [
        ChannelAddress.fromString("_sum/EssActivePower"),
        ChannelAddress.fromString("_sum/EssReactivePower"),
        ChannelAddress.fromString("_sum/EssSoc"),
        ChannelAddress.fromString("_sum/GridActivePower"),
        ChannelAddress.fromString("_sum/ConsumptionActivePower"),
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
    }

    /** Active Power P Setpoint (-10,000 W to +10,000 W) */
    public onActivePowerChange(event: CustomEvent): void {
        const val = Number(event.detail.value);
        this.activePower.set(val);
        this.sendActivePowerConfig(val);
    }

    /** Reactive Power Q Setpoint (-5,000 var to +5,000 var) */
    public onReactivePowerChange(event: CustomEvent): void {
        const val = Number(event.detail.value);
        this.reactivePower.set(val);
        this.sendReactivePowerConfig(val);
    }

    /** Simulated Household Grid Load */
    public onGridLoadChange(event: CustomEvent): void {
        const val = Number(event.detail.value);
        this.gridLoad.set(val);
        this.sendGridLoadChannel(val);
    }

    /** Simulated Solar PV Generation */
    public onPvPowerChange(event: CustomEvent): void {
        const val = Number(event.detail.value);
        this.pvPower.set(val);
        this.sendPvPowerChannel(val);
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
        this.websocket.sendRequest(request);
    }

    /** Presets */
    public applyPreset(presetName: string): void {
        switch (presetName) {
            case "max_charge":
                this.activePower.set(-10000);
                this.reactivePower.set(0);
                this.sendActivePowerConfig(-10000);
                this.sendReactivePowerConfig(0);
                break;
            case "max_discharge":
                this.activePower.set(10000);
                this.reactivePower.set(0);
                this.sendActivePowerConfig(10000);
                this.sendReactivePowerConfig(0);
                break;
            case "peak_shaving":
                this.activePower.set(5000);
                this.gridLoad.set(12000);
                this.sendActivePowerConfig(5000);
                this.sendGridLoadChannel(12000);
                break;
            case "solar_peak":
                this.pvPower.set(10000);
                this.sendPvPowerChannel(10000);
                break;
            case "off_grid":
                this.activePower.set(0);
                this.gridLoad.set(0);
                this.sendActivePowerConfig(0);
                this.sendGridLoadChannel(0);
                break;
        }
    }

    private sendActivePowerConfig(val: number): void {
        this.websocket.sendRequest(
            new UpdateComponentConfigRequest({
                componentId: "ctrlFixActivePower0",
                properties: [{ name: "power", value: val }],
            }),
        );
    }

    private sendReactivePowerConfig(val: number): void {
        this.websocket.sendRequest(
            new UpdateComponentConfigRequest({
                componentId: "ctrlFixReactivePower0",
                properties: [
                    { name: "mode", value: "MANUAL_ON" },
                    { name: "power", value: val },
                    { name: "ess.id", value: "ess0" }
                ],
            }),
        );
    }

    private sendGridLoadChannel(val: number): void {
        this.websocket.sendRequest(
            new SetChannelValueRequest({
                componentId: "meter0",
                channelId: "ActivePower",
                value: val,
            }),
        );
    }

    private sendPvPowerChannel(val: number): void {
        this.websocket.sendRequest(
            new SetChannelValueRequest({
                componentId: "meter1",
                channelId: "ActivePower",
                value: val,
            }),
        );
    }
}
