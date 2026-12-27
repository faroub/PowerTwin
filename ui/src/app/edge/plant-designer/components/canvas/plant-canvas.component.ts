import { ChangeDetectionStrategy, Component, ElementRef, HostListener, inject, signal, Signal, viewChild, WritableSignal, } from "@angular/core";
import { FormsModule } from "@angular/forms";
import { AlertController } from "@ionic/angular";
import { TranslateService } from "@ngx-translate/core";
import { CommonUiModule } from "src/app/shared/common-ui.module";
import { Edge } from "src/app/shared/components/edge/edge";
import { CreateComponentConfigRequest } from "src/app/shared/jsonrpc/request/createComponentConfigRequest";
import { Service } from "src/app/shared/service/service";
import { Websocket } from "src/app/shared/service/websocket";
import { DeviceType, DeployStatus, getDeviceTypeInfo, PlantDesign, DEVICE_TYPE_REGISTRY, } from "../../models/plant-design";
import { DeployResult, EdgeDeployService } from "../../services/edge-deploy-service";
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
    imports: [CommonUiModule, FormsModule],
    templateUrl: "./plant-canvas.component.html",
    styleUrls: ["./plant-canvas.component.scss"],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class PlantCanvasComponent {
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

    public readonly design: Signal<PlantDesign>;

    private readonly designService: PlantDesignService = inject(PlantDesignService);
    private readonly deployService: EdgeDeployService = inject(EdgeDeployService);
    private readonly websocket: Websocket = inject(Websocket);
    private readonly service: Service = inject(Service);
    private readonly translate: TranslateService = inject(TranslateService);
    private readonly alertController: AlertController = inject(AlertController);

    private readonly canvasSvg = viewChild<ElementRef<SVGSVGElement>>("canvasSvg");

    private isDragging = false;
    private dragStart: Point = { x: 0, y: 0 };
    private dragDeviceId = "";
    private dragOffset: Point = { x: 0, y: 0 };
    private isConnecting = false;
    private connectionSourceDeviceId = "";

    public constructor() {
        this.design = this.designService.design;
    }

    public get svgWidth(): number {
        return CANVAS_WIDTH;
    }

    public get svgHeight(): number {
        return CANVAS_HEIGHT;
    }

    public get connectionsWithPoints(): {
        id: string;
        sourceDeviceId: string;
        targetDeviceId: string;
        label: string;
        x1: number;
        y1: number;
        x2: number;
        y2: number;
    }[] {
        const devicesById = new Map(this.design().devices.map((d) => [d.id, d]));
        return this.design().connections.map((conn) => {
            const source = devicesById.get(conn.sourceDeviceId);
            const target = devicesById.get(conn.targetDeviceId);
            if (source == null || target == null) {
                return {
                    id: conn.id,
                    sourceDeviceId: conn.sourceDeviceId,
                    targetDeviceId: conn.targetDeviceId,
                    label: conn.label,
                    x1: 0,
                    y1: 0,
                    x2: 0,
                    y2: 0,
                };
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
            this.cancelConnection();
            this.selectedDeviceId.set(null);
            this.selectedDeviceIds.set(new Set<string>());
            this.closeContextMenu();
            return;
        }

        if (event.key === "Delete" || event.key === "Backspace") {
            // Never delete devices while the user is typing in a form field
            if (this.isFormFieldEvent(event)) {
                return;
            }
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
        this.closeContextMenu();
    }

    public selectAll(): void {
        const ids = new Set<string>(this.design().devices.map((d) => d.id));
        const first = ids.values().next().value;
        if (first != null) {
            this.selectedDeviceId.set(first);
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
            const target = event.currentTarget as HTMLElement | SVGElement | null;
            const targetDeviceId = target?.dataset?.deviceId ?? null;
            if (targetDeviceId != null && targetDeviceId !== this.connectionSourceDeviceId) {
                this.onCompleteConnection(targetDeviceId);
            } else {
                this.cancelConnection();
            }
            return;
        }

        if (!this.isDragging) {
            return;
        }
        this.isDragging = false;
        this.dragDeviceId = "";
    }

    public onMouseMove(event: MouseEvent): void {
        if (this.isConnecting) {
            const point = this.clientToSvgPoint(event.clientX, event.clientY);
            this.connectionTempX.set(point.x);
            this.connectionTempY.set(point.y);
        }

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

        this.designService.updateDevice(device.id, { x: newX, y: newY });
    }

    public onAddDevice(type: DeviceType): void {
        // Offset each new device so they don't stack on the same spot
        const offset = (this.design().devices.length % 8) * 30;
        this.designService.addDevice(type, 100 + offset, 100 + offset);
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
            this.cancelConnection();
            return;
        }
        const alreadyConnected = this.design().connections.some(
            (c) => c.sourceDeviceId === this.connectionSourceDeviceId && c.targetDeviceId === targetDeviceId,
        );
        if (!alreadyConnected) {
            this.designService.addConnection(this.connectionSourceDeviceId, targetDeviceId);
        }
        this.cancelConnection();
    }

    public onDeleteConnection(connectionId: string): void {
        this.designService.removeConnection(connectionId);
    }

    public async onEditConnectionLabel(connectionId: string, event: MouseEvent): Promise<void> {
        event.stopPropagation();
        const alert = await this.alertController.create({
            header: this.translate.instant("PLANT_DESIGN.EDIT_CONNECTION_LABEL"),
            inputs: [
                {
                    name: "label",
                    placeholder: this.translate.instant("PLANT_DESIGN.CONNECTION_LABEL_PLACEHOLDER"),
                },
            ],
            buttons: [
                {
                    text: this.translate.instant("PLANT_DESIGN.CANCEL"),
                    role: "cancel",
                },
                {
                    text: this.translate.instant("PLANT_DESIGN.SAVE"),
                    role: "confirm",
                },
            ],
        });
        await alert.present();
        const result = await alert.onDidDismiss();
        const data = result.data as { values?: { label?: unknown } } | undefined;
        const label = data?.values?.label;
        if (result.role === "confirm" && typeof label === "string") {
            this.designService.updateConnectionLabel(connectionId, label);
        }
    }

    public onVendorChange(deviceId: string, vendor: string): void {
        this.designService.updateDevice(deviceId, { vendor });
    }

    public onModelChange(deviceId: string, model: string): void {
        this.designService.updateDevice(deviceId, { model });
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

        // Validate numeric properties: must be a valid number
        const numericKeys = ["capacity", "maxPower", "power", "targetGridSetpoint"];
        const newValue = input.value;
        if (numericKeys.includes(key)) {
            const parsed = Number(newValue);
            if (newValue !== "" && !Number.isFinite(parsed)) {
                this.setPropertyError(deviceId, key, this.translate.instant("PLANT_DESIGN.ERROR_INVALID_NUMBER"));
                return;
            }
            if (newValue !== "") {
                this.designService.updateDevice(deviceId, { properties: { ...device.properties, [key]: parsed } });
                this.clearPropertyError(deviceId, key);
                return;
            }
        }

        this.clearPropertyError(deviceId, key);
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
        const edge = this.service.currentEdge();
        if (edge == null) {
            await this.service.toast(this.translate.instant("PLANT_DESIGN.NO_EDGE_SELECTED"), "danger");
            return;
        }
        if (!edge.isOnline) {
            await this.service.toast(this.translate.instant("PLANT_DESIGN.EDGE_OFFLINE"), "danger");
            return;
        }
        // Capability gate: an offline Edge cannot accept component-config RPCs. Version gating via
        // edge.isVersionAtLeast(...) should be enabled here once the minimum Edge version supporting
        // createComponentConfig/updateComponentConfig is confirmed with the backend team (see AGENTS.md).

        // Sync deployed component state: if the Edge restarted, previously deployed component IDs may no
        // longer exist. Clear stale mappings so those devices are re-created instead of failing to update.
        await this.syncDeployedComponentsWithEdge(edge);

        let deployResult: DeployResult;
        try {
            deployResult = this.deployService.deployRequests(this.design());
        } catch (error) {
            console.error("Invalid plant design:", error);
            const key = String(error?.message ?? "").includes("connection")
                ? this.translate.instant("PLANT_DESIGN.DEPLOY_INVALID_CONNECTION")
                : this.translate.instant("PLANT_DESIGN.DEPLOY_INVALID_REFERENCE");
            await this.service.toast(key, "danger");
            return;
        }

        // Mark all devices as deploying
        this.designService.setAllDeployStatus("deploying");
        this.isDeploying.set(true);

        const createdComponentIds: string[] = [];
        let deployFailed = false;

        for (const entry of deployResult.entries) {
            try {
                await this.websocket.sendRequest(entry.request);
                if (entry.request instanceof CreateComponentConfigRequest) {
                    createdComponentIds.push(entry.componentId);
                }
            } catch (err) {
                console.error("Deploy failed:", err);
                deployFailed = true;
                break;
            }
        }

        if (deployFailed) {
            // Rollback: delete the components that were actually created
            const rollbackRequests = this.deployService.rollbackRequests(createdComponentIds);
            let rollbackFailed = false;
            for (const rollbackRequest of rollbackRequests) {
                try {
                    await this.websocket.sendRequest(rollbackRequest);
                } catch (rollbackErr) {
                    console.error("Rollback failed:", rollbackErr);
                    rollbackFailed = true;
                }
            }

            const message = rollbackFailed
                ? this.translate.instant("PLANT_DESIGN.DEPLOY_ROLLBACK_INCOMPLETE")
                : this.translate.instant("PLANT_DESIGN.DEPLOY_FAILED_ROLLED_BACK");
            this.designService.setAllDeployStatus("failed", message);
            await this.service.toast(this.translate.instant("PLANT_DESIGN.DEPLOY_FAILED"), "danger");
        } else {
            // Re-import component IDs back into the design
            let deployedCount = 0;
            for (const device of this.design().devices) {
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

        const point = this.clientToSvgPoint(event.clientX, event.clientY);
        this.contextMenuPosition.set({ x: point.x, y: point.y });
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

    public onContextMenuSelectAll(): void {
        this.closeContextMenu();
        this.selectAll();
    }

    public onContextMenuSelectNone(): void {
        this.closeContextMenu();
        this.selectNone();
    }

    private cancelConnection(): void {
        this.isConnecting = false;
        this.connectionSourceDeviceId = "";
    }

    private clientToSvgPoint(clientX: number, clientY: number): Point {
        const svg = this.canvasSvg()?.nativeElement;
        const ctm = svg?.getScreenCTM();
        if (svg == null || ctm == null) {
            return { x: clientX, y: clientY };
        }
        const point = svg.createSVGPoint();
        point.x = clientX;
        point.y = clientY;
        const transformed = point.matrixTransform(ctm.inverse());
        return { x: transformed.x, y: transformed.y };
    }

    private setPropertyError(deviceId: string, key: string, message: string): void {
        const errors = this.propertyErrors().filter((e) => !(e.deviceId === deviceId && e.key === key));
        this.propertyErrors.set([...errors, { deviceId, key, message }]);
    }

    private clearPropertyError(deviceId: string, key: string): void {
        const errors = this.propertyErrors().filter((e) => !(e.deviceId === deviceId && e.key === key));
        this.propertyErrors.set(errors);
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

    /**
     * Syncs the locally stored component IDs with the Edge. If the Edge was restarted, previously deployed
     * components no longer exist; clearing their mapping lets those devices be re-created on the next deploy
     * instead of failing to update a non-existent component.
     */
    private async syncDeployedComponentsWithEdge(edge: Edge): Promise<void> {
        const staleDeviceIds: string[] = [];
        for (const device of this.design().devices) {
            if (device.componentId == null) {
                continue;
            }
            try {
                await edge.getChannels(this.websocket, device.componentId);
                // Component still exists on the Edge
            } catch {
                // Component no longer exists on the Edge (e.g. Edge restarted) — clear mapping so it is re-created
                staleDeviceIds.push(device.id);
            }
        }
        for (const deviceId of staleDeviceIds) {
            this.designService.setComponentId(deviceId, null);
            this.designService.setDeployStatus(deviceId, "idle");
        }
    }

    /**
     * @param event A keyboard event
     * @returns True if the event originated from a text input field, so that typing is not interrupted
     */
    private isFormFieldEvent(event: KeyboardEvent): boolean {
        const target = event.target as HTMLElement | null;
        return (
            target != null && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable)
        );
    }
}
