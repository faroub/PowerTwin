import { CommonModule } from "@angular/common";
import { ChangeDetectionStrategy, Component, effect, HostListener, inject, signal, WritableSignal } from "@angular/core";
import { FormsModule } from "@angular/forms";
import { AlertController } from "@ionic/angular";
import { TranslateService } from "@ngx-translate/core";
import { Service } from "src/app/shared/service/service";
import { Websocket } from "src/app/shared/service/websocket";
import { DeviceType, DeployStatus, getDeviceTypeInfo, DEVICE_TYPE_REGISTRY } from "../../models/plant-design";
import { EdgeDeployService, DeployResult } from "../../services/edge-deploy-service";
import { PlantDesignService } from "../../services/plant-design-service";

interface Point {
    readonly x: number;
    readonly y: number;
}

const GRID_SIZE = 40;
const CANVAS_WIDTH = 1200;
const CANVAS_HEIGHT = 800;

@Component({
    selector: "app-plant-canvas",
    standalone: true,
    imports: [CommonModule, FormsModule],
    templateUrl: "./plant-canvas.component.html",
    styleUrls: ["./plant-canvas.component.scss"],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class PlantCanvasComponent {
    public readonly design: WritableSignal<PlantDesign> = signal(
        this.designService.getDesign(),
    );

    public readonly deviceTypes = DEVICE_TYPE_REGISTRY;

    public readonly isDeploying = signal(false);

    public readonly selectedDeviceId: WritableSignal<string | null> = signal(null);
    public readonly selectedDeviceIds: WritableSignal<Set<string>> = signal(new Set<string>());
    public readonly hoveredConnection: WritableSignal<{ source: string; target: string } | null> = signal(null);

    public readonly connectionTempX: WritableSignal<number> = signal(0);
    public readonly connectionTempY: WritableSignal<number> = signal(0);

    public readonly contextMenuPosition: WritableSignal<{ x: number; y: number } | null> = signal(null);
    public readonly contextMenuTarget: WritableSignal<string | null> = signal(null);

    public readonly propertyErrors: WritableSignal<{ deviceId: string; key: string; message: string }[]> = signal([]);

    private readonly designService: PlantDesignService = inject(PlantDesignService);
    private readonly deployService: EdgeDeployService = inject(EdgeDeployService);
    private readonly websocket: Websocket = inject(Websocket);
    private readonly service: Service = inject(Service);
    private readonly translate: TranslateService = inject(TranslateService);
    private readonly alertController: AlertController = inject(AlertController);

    private isDragging = false;
    private dragStart: Point = { x: 0, y: 0 };
    private dragDeviceId = "";
    private dragOffset: Point = { x: 0, y: 0 };
    private isConnecting = false;
    private connectionSourceDeviceId = "";

    constructor() {
        effect(() => {
            this.design.set(this.designService.getDesign());
        });
    }

    public get svgWidth(): number {
        return CANVAS_WIDTH;
    }

    public get svgHeight(): number {
        return CANVAS_HEIGHT;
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

    @HostListener("document:keydown", ["$event"])
    public onKeydown(event: KeyboardEvent): void {
        if (event.key === "Escape") {
            this.isConnecting = false;
            this.connectionSourceDeviceId = "";
            this.selectedDeviceId.set(null);
            this.selectedDeviceIds.set(new Set<string>());
            this.closeContextMenu();
            return;
        }

        if (event.key === "Delete" || event.key === "Backspace") {
            event.preventDefault();
            const selectedId = this.selectedDeviceId();
            if (selectedId != null) {
                void this.onDeleteDevice(selectedId);
            }
            return;
        }
    }

    public getDeviceInfo(type: DeviceType): { label: string; color: string; width: number; height: number } {
        const info = getDeviceTypeInfo(type);
        return { label: info.label, color: info.color, width: info.width, height: info.height };
    }

    public getDeviceDeployStatus(deviceId: string): DeployStatus {
        const device = this.design().devices.find((d) => d.id === deviceId);
        return device?.deployStatus ?? "idle";
    }

    public getDeviceDeployError(deviceId: string): string | null {
        const device = this.design().devices.find((d) => d.id === deviceId);
        return device?.deployError ?? null;
    }

    public isDeviceSelected(deviceId: string): boolean {
        return this.selectedDeviceId() === deviceId;
    }

    public isDeviceMultiSelected(deviceId: string): boolean {
        return this.selectedDeviceIds().has(deviceId);
    }

    public onDeviceClick(deviceId: string, event: MouseEvent): void {
        event.stopPropagation();
        this.selectedDeviceId.set(deviceId);
        this.selectedDeviceIds.set(new Set<string>([deviceId]));
    }

    public onCanvasClick(): void {
        this.selectedDeviceId.set(null);
        this.selectedDeviceIds.set(new Set<string>());
    }

    public selectAll(): void {
        const ids = new Set<string>(this.design().devices.map((d) => d.id));
        if (ids.size > 0) {
            this.selectedDeviceId.set(ids.values().next().value as string);
        }
        this.selectedDeviceIds.set(ids);
    }

    public selectNone(): void {
        this.selectedDeviceId.set(null);
        this.selectedDeviceIds.set(new Set<string>());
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
        let newX = this.dragOffset.x + dx;
        let newY = this.dragOffset.y + dy;

        // Grid snap
        newX = Math.round(newX / GRID_SIZE) * GRID_SIZE;
        newY = Math.round(newY / GRID_SIZE) * GRID_SIZE;

        // Bounds checking: clamp to canvas bounds
        newX = Math.max(0, Math.min(newX, CANVAS_WIDTH - device.width));
        newY = Math.max(0, Math.min(newY, CANVAS_HEIGHT - device.height));

        device.x = newX;
        device.y = newY;
        this.designService.updateDevice(device.id, { x: device.x, y: device.y });
    }

    public onAddDevice(type: DeviceType): void {
        this.designService.addDevice(type, 100, 100);
    }

    public async onDeleteDevice(deviceId: string): Promise<void> {
        const confirmed = await this.showDeleteConfirmation();
        if (!confirmed) {
            return;
        }
        this.designService.removeDevice(deviceId);
        if (this.selectedDeviceId() === deviceId) {
            this.selectedDeviceId.set(null);
        }
        this.selectedDeviceIds.set(new Set<string>());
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

    public editConnectionLabel(connectionId: string, newLabel: string): void {
        this.designService.setDesign({
            ...this.design(),
            connections: this.design().connections.map((c) =>
                c.id === connectionId ? { ...c, label: newLabel } : c,
            ),
            updatedAt: new Date().toISOString(),
        });
    }

    public onPropertyChange(deviceId: string, key: string, event: Event): void {
        const input = event.target as HTMLInputElement | null;
        if (input == null) {
            return;
        }

        const device = this.design().devices.find((d) => d.id === deviceId);
        if (device == null) {
            return;
        }

        const newValue = input.value;
        const errors = this.propertyErrors();

        // Validate numeric properties: must be a valid number
        const numericKeys = ["capacity", "maxPower", "power", "targetGridSetpoint"];
        if (numericKeys.includes(key)) {
            const parsed = Number(newValue);
            if (newValue !== "" && (Number.isNaN(parsed) || !Number.isFinite(parsed))) {
                const updatedErrors = errors.filter((e) => !(e.deviceId === deviceId && e.key === key));
                updatedErrors.push({ deviceId, key, message: "PLANT_DESIGN.ERROR_INVALID_NUMBER" });
                this.propertyErrors.set(updatedErrors);
                return;
            }
        }

        // Clear any existing error for this property
        const updatedErrors = errors.filter((e) => !(e.deviceId === deviceId && e.key === key));
        this.propertyErrors.set(updatedErrors);

        // Update the property value
        this.designService.updateDevice(deviceId, { properties: { ...device.properties, [key]: newValue } });
    }

    public getPropertyError(deviceId: string, key: string): string | null {
        const error = this.propertyErrors().find((e) => e.deviceId === deviceId && e.key === key);
        return error != null ? error.message : null;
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
        const deployResult: DeployResult = this.deployService.deployRequests(design);

        // Mark all devices as deploying
        this.designService.setAllDeployStatus("deploying");
        this.isDeploying.set(true);

        let deployFailed = false;

        for (const request of deployResult.requests) {
            try {
                await this.websocket.sendRequest(request);
            } catch (err) {
                console.error("Deploy failed:", err);
                deployFailed = true;
                break;
            }
        }

        if (deployFailed) {
            // Rollback: delete already-created components
            const rollbackRequests = this.deployService.rollbackRequests(deployResult.deviceComponentIds);
            for (const rollbackRequest of rollbackRequests) {
                try {
                    await this.websocket.sendRequest(rollbackRequest);
                } catch (rollbackErr) {
                    console.error("Rollback failed:", rollbackErr);
                }
            }

            this.designService.setAllDeployStatus("failed", "Deploy failed. Rolled back.");
            await this.service.toast(
                this.translate.instant("PLANT_DESIGN.DEPLOY_FAILED"),
                "danger",
            );
        } else {
            // Re-import component IDs back into the design
            let deployedCount = 0;
            for (const device of design.devices) {
                const componentId = deployResult.deviceComponentIds.get(device.id);
                if (componentId != null) {
                    this.designService.setComponentId(device.id, componentId);
                    this.designService.setDeployStatus(device.id, "success");
                    deployedCount++;
                } else {
                    this.designService.setDeployStatus(device.id, "idle");
                }
            }

            await this.service.toast(
                this.translate.instant("PLANT_DESIGN.DEPLOY_SUCCESS", { edgeId: edge.id, count: deployedCount }),
                "success",
            );
        }

        this.isDeploying.set(false);
    }

    public async onContextMenu(event: MouseEvent, deviceId: string | null): Promise<void> {
        event.preventDefault();
        event.stopPropagation();

        const svg = document.querySelector(".canvas-svg") as SVGSVGElement | null;
        let svgX = event.clientX;
        let svgY = event.clientY;
        if (svg != null) {
            const ctm = svg.getScreenCTM();
            if (ctm != null) {
                const point = svg.createSVGPoint();
                point.x = event.clientX;
                point.y = event.clientY;
                const svgP = point.matrixTransform(ctm.inverse());
                svgX = svgP.x;
                svgY = svgP.y;
            }
        }

        this.contextMenuPosition.set({ x: svgX, y: svgY });
        this.contextMenuTarget.set(deviceId);
    }

    public closeContextMenu(): void {
        this.contextMenuPosition.set(null);
        this.contextMenuTarget.set(null);
    }

    public async onContextMenuDelete(deviceId: string | null): Promise<void> {
        this.closeContextMenu();
        if (deviceId != null) {
            await this.onDeleteDevice(deviceId);
        }
    }

    public async onContextMenuSelectAll(): Promise<void> {
        this.closeContextMenu();
        this.selectAll();
    }

    public async onContextMenuSelectNone(): Promise<void> {
        this.closeContextMenu();
        this.selectNone();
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

    private async showDeleteConfirmation(): Promise<boolean> {
        const alert = await this.alertController.create({
            header: this.translate.instant("PLANT_DESIGN.DELETE_CONFIRM_TITLE"),
            message: this.translate.instant("PLANT_DESIGN.DELETE_CONFIRM_MESSAGE"),
            buttons: [
                {
                    text: this.translate.instant("PLANT_DESIGN.CANCEL"),
                    role: "cancel",
                },
                {
                    text: this.translate.instant("PLANT_DESIGN.DELETE"),
                    role: "destructive",
                },
            ],
        });
        await alert.present();
        const result = await alert.onDidDismiss();
        return result.role === "destructive";
    }
}
