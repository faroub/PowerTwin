import { ChangeDetectionStrategy, Component, effect, inject, signal, WritableSignal } from "@angular/core";
import { CommonModule } from "@angular/common";
import { FormsModule } from "@angular/forms";
import { PlantDesignService } from "../../services/plant-design-service";
import { EdgeDeployService } from "../../services/edge-deploy-service";
import { Websocket } from "src/app/shared/service/websocket";
import { Service } from "src/app/shared/service/service";
import { TranslateService } from "@ngx-translate/core";
import { DeviceType, getDeviceTypeInfo, DEVICE_TYPE_REGISTRY } from "../../models/plant-design";

interface Point {
    readonly x: number;
    readonly y: number;
}

@Component({
    selector: "app-plant-canvas",
    standalone: true,
    imports: [CommonModule, FormsModule],
    templateUrl: "./plant-canvas.component.html",
    styleUrls: ["./plant-canvas.component.scss"],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class PlantCanvasComponent {
    private readonly designService: PlantDesignService = inject(PlantDesignService);
    private readonly deployService: EdgeDeployService = inject(EdgeDeployService);
    private readonly websocket: Websocket = inject(Websocket);
    private readonly service: Service = inject(Service);
    private readonly translate: TranslateService = inject(TranslateService);

    private isDragging = false;
    private dragStart: Point = { x: 0, y: 0 };
    private dragDeviceId = "";
    private dragOffset: Point = { x: 0, y: 0 };
    private isConnecting = false;
    private connectionSourceDeviceId = "";

    public readonly design: WritableSignal<PlantDesign> = signal(
        this.designService.getDesign(),
    );

    public readonly deviceTypes = DEVICE_TYPE_REGISTRY;

    public readonly selectedDeviceId: WritableSignal<string | null> = signal(null);
    public readonly hoveredConnection: WritableSignal<{ source: string; target: string } | null> = signal(null);

    public readonly connectionTempX: WritableSignal<number> = signal(0);
    public readonly connectionTempY: WritableSignal<number> = signal(0);

    constructor() {
        effect(() => {
            this.design.set(this.designService.getDesign());
        });
    }

    public get svgWidth(): number {
        return 1200;
    }

    public get svgHeight(): number {
        return 800;
    }

    public get connectionsWithPoints(): { id: string; sourceDeviceId: string; targetDeviceId: string; label: string; x1: number; y1: number; x2: number; y2: number }[] {
        const devicesById = new Map(this.design().devices.map((d) => [d.id, d]));
        return this.design().connections.map((conn) => {
            const source = devicesById.get(conn.sourceDeviceId);
            const target = devicesById.get(conn.targetDeviceId);
            if (source == null || target == null) {
                return { id: conn.id, sourceDeviceId: conn.sourceDeviceId, targetDeviceId: conn.targetDeviceId, label: conn.label, x1: 0, y1: 0, x2: 0, y2: 0 };
            }
            return {
                id: conn.id,
                sourceDeviceId: conn.sourceDeviceId,
                targetDeviceId: conn.targetDeviceId,
                label: conn.label,
                x1: source.x + source.width / 2,
                y1: source.y + source.height / 2,
                x2: target.x + target.width / 2,
                y2: target.y + target.height / 2,
            };
        });
    }

    public getDeviceInfo(type: DeviceType): { label: string; color: string; width: number; height: number } {
        const info = getDeviceTypeInfo(type);
        return { label: info.label, color: info.color, width: info.width, height: info.height };
    }

    public isDeviceSelected(deviceId: string): boolean {
        return this.selectedDeviceId() === deviceId;
    }

    public onDeviceClick(deviceId: string, event: MouseEvent): void {
        event.stopPropagation();
        this.selectedDeviceId.set(deviceId);
    }

    public onCanvasClick(): void {
        this.selectedDeviceId.set(null);
    }

    public onDeviceMouseDown(deviceId: string, event: MouseEvent): void {
        event.stopPropagation();
        const device = this.design().devices.find((d) => d.id === deviceId);
        if (device == null) {
            return;
        }
        this.isDragging = true;
        this.dragDeviceId = deviceId;
        this.dragStart = { x: event.clientX, y: event.clientY };
        this.dragOffset = { x: device.x, y: device.y };
    }

    public onDeviceMouseUp(event: MouseEvent): void {
        if (this.isConnecting) {
            // Try to complete connection to a target device
            const targetDevice = this.design().devices.find((d) => {
                const rect = this.getDeviceRectAt(event.clientX, event.clientY);
                return rect != null && d.id !== this.connectionSourceDeviceId;
            });
            if (targetDevice != null) {
                this.onCompleteConnection(targetDevice.id);
            } else {
                this.isConnecting = false;
                this.connectionSourceDeviceId = "";
            }
        }

        if (!this.isDragging) {
            return;
        }
        this.isDragging = false;
        const device = this.design().devices.find((d) => d.id === this.dragDeviceId);
        if (device == null) {
            return;
        }
        this.designService.updateDevice(device.id, { x: device.x, y: device.y });
        this.dragDeviceId = "";
    }

    public onMouseMove(event: MouseEvent): void {
        this.connectionTempX.set(event.clientX);
        this.connectionTempY.set(event.clientY);

        if (!this.isDragging) {
            return;
        }
        const device = this.design().devices.find((d) => d.id === this.dragDeviceId);
        if (device == null) {
            return;
        }
        const dx = event.clientX - this.dragStart.x;
        const dy = event.clientY - this.dragStart.y;
        device.x = this.dragOffset.x + dx;
        device.y = this.dragOffset.y + dy;
        this.designService.updateDevice(device.id, { x: device.x, y: device.y });
    }

    public onAddDevice(type: DeviceType): void {
        this.designService.addDevice(type, 100, 100);
    }

    public onDeleteDevice(deviceId: string): void {
        this.designService.removeDevice(deviceId);
        if (this.selectedDeviceId() === deviceId) {
            this.selectedDeviceId.set(null);
        }
    }

    public onStartConnection(deviceId: string): void {
        this.isConnecting = true;
        this.connectionSourceDeviceId = deviceId;
    }

    public onCompleteConnection(targetDeviceId: string): void {
        if (!this.isConnecting || this.connectionSourceDeviceId === targetDeviceId) {
            this.isConnecting = false;
            this.connectionSourceDeviceId = "";
            return;
        }
        const alreadyConnected = this.design().connections.some(
            (c) => c.sourceDeviceId === this.connectionSourceDeviceId && c.targetDeviceId === targetDeviceId,
        );
        if (!alreadyConnected) {
            this.designService.addConnection(this.connectionSourceDeviceId, targetDeviceId);
        }
        this.isConnecting = false;
        this.connectionSourceDeviceId = "";
    }

    public onDeleteConnection(connectionId: string): void {
        this.designService.removeConnection(connectionId);
    }

    public isConnectionHovered(source: string, target: string): boolean {
        const h = this.hoveredConnection();
        return h != null && h.source === source && h.target === target;
    }

    public getConnectionSourceX(): number {
        const device = this.design().devices.find((d) => d.id === this.connectionSourceDeviceId);
        if (device == null) {
            return 0;
        }
        return device.x + device.width / 2;
    }

    public getConnectionSourceY(): number {
        const device = this.design().devices.find((d) => d.id === this.connectionSourceDeviceId);
        if (device == null) {
            return 0;
        }
        return device.y + device.height / 2;
    }

    private getDeviceRectAt(clientX: number, clientY: number): { id: string; x: number; y: number; width: number; height: number } | null {
        const svg = document.querySelector(".canvas-svg") as SVGSVGElement | null;
        if (svg == null) {
            return null;
        }
        const ctm = svg.getScreenCTM();
        if (ctm == null) {
            return null;
        }
        const point = svg.createSVGPoint();
        point.x = clientX;
        point.y = clientY;
        const svgP = point.matrixTransform(ctm.inverse());

        for (const device of this.design().devices) {
            if (
                svgP.x >= device.x &&
                svgP.x <= device.x + device.width &&
                svgP.y >= device.y &&
                svgP.y <= device.y + device.height
            ) {
                return device;
            }
        }
        return null;
    }

    public async deployToEdge(): Promise<void> {
        const edge = await this.service.getCurrentEdge();
        if (edge == null) {
            await this.service.toast(
                this.translate.instant("PLANT_DESIGN.NO_EDGE_SELECTED"),
                "danger",
            );
            return;
        }

        const design = this.designService.getDesign();
        const requests = this.deployService.deployRequests(design);

        for (const request of requests) {
            try {
                await this.websocket.sendRequest(request);
            } catch (err) {
                console.error("Deploy failed:", err);
                await this.service.toast(
                    this.translate.instant("PLANT_DESIGN.DEPLOY_FAILED"),
                    "danger",
                );
                return;
            }
        }

        await this.service.toast(
            this.translate.instant("PLANT_DESIGN.DEPLOY_SUCCESS", { edgeId: edge.id, count: requests.length }),
            "success",
        );
    }
}
