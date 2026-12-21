import { Injectable, signal, WritableSignal } from "@angular/core";
import { JsonUtils } from "src/app/shared/utils/json/json-utils";
import {
    PlantDesign,
    PlantDevice,
    DeployStatus,
    DeviceType,
    createEmptyPlantDesign,
    createDevice,
    createConnection,
} from "../models/plant-design";

/**
 * Service for saving, loading, and managing plant designs.
 * Designs are persisted as JSON files via the browser's file API.
 */
@Injectable({ providedIn: "root" })
export class PlantDesignService {
    private readonly currentDesign: WritableSignal<PlantDesign> = signal(
        createEmptyPlantDesign("New Plant"),
    );

    public getDesign(): PlantDesign {
        return this.currentDesign();
    }

    public setDesign(design: PlantDesign): void {
        this.currentDesign.set(design);
    }

    public newDesign(name: string): void {
        this.currentDesign.set(createEmptyPlantDesign(name));
    }

    public addDevice(type: string, x: number, y: number): void {
        const id = this.generateDeviceId(type);
        const device = createDevice(id, type as DeviceType, x, y);
        this.currentDesign.set({
            ...this.currentDesign(),
            devices: [...this.currentDesign().devices, device],
            updatedAt: new Date().toISOString(),
        });
    }

    public removeDevice(deviceId: string): void {
        this.currentDesign.set({
            ...this.currentDesign(),
            devices: this.currentDesign().devices.filter((d) => d.id !== deviceId),
            connections: this.currentDesign().connections.filter(
                (c) => c.sourceDeviceId !== deviceId && c.targetDeviceId !== deviceId,
            ),
            updatedAt: new Date().toISOString(),
        });
    }

    public updateDevice(deviceId: string, updates: Partial<PlantDevice>): void {
        this.currentDesign.set({
            ...this.currentDesign(),
            devices: this.currentDesign().devices.map((d) =>
                d.id === deviceId ? { ...d, ...updates } : d,
            ),
            updatedAt: new Date().toISOString(),
        });
    }

    public setDeployStatus(deviceId: string, status: DeployStatus, error: string | null = null): void {
        this.currentDesign.set({
            ...this.currentDesign(),
            devices: this.currentDesign().devices.map((d) =>
                d.id === deviceId ? { ...d, deployStatus: status, deployError: error } : d,
            ),
            updatedAt: new Date().toISOString(),
        });
    }

    public setComponentId(deviceId: string, componentId: string): void {
        this.currentDesign.set({
            ...this.currentDesign(),
            devices: this.currentDesign().devices.map((d) =>
                d.id === deviceId ? { ...d, componentId } : d,
            ),
            updatedAt: new Date().toISOString(),
        });
    }

    public setAllDeployStatus(status: DeployStatus): void {
        this.currentDesign.set({
            ...this.currentDesign(),
            devices: this.currentDesign().devices.map((d) => ({ ...d, deployStatus: status, deployError: null })),
            updatedAt: new Date().toISOString(),
        });
    }

    public addConnection(sourceDeviceId: string, targetDeviceId: string): void {
        const id = `conn-${this.currentDesign().connections.length + 1}`;
        const connection = createConnection(id, sourceDeviceId, targetDeviceId, "");
        this.currentDesign.set({
            ...this.currentDesign(),
            connections: [...this.currentDesign().connections, connection],
            updatedAt: new Date().toISOString(),
        });
    }

    public removeConnection(connectionId: string): void {
        this.currentDesign.set({
            ...this.currentDesign(),
            connections: this.currentDesign().connections.filter((c) => c.id !== connectionId),
            updatedAt: new Date().toISOString(),
        });
    }

    public updateDesignMeta(name: string, description: string): void {
        this.currentDesign.set({
            ...this.currentDesign(),
            name,
            description,
            updatedAt: new Date().toISOString(),
        });
    }

    public exportToJson(): string {
        return JSON.stringify(this.currentDesign(), null, 2);
    }

    public importFromJson(json: string): boolean {
        try {
            const design = JsonUtils.safeJsonParse<PlantDesign>(json);
            if (design == null || !this.isValidPlantDesign(design)) {
                return false;
            }
            this.currentDesign.set(design);
            return true;
        } catch {
            return false;
        }
    }

    public downloadJson(filename: string): void {
        const json = this.exportToJson();
        const blob = new Blob([json], { type: "application/json" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `${filename}.json`;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        URL.revokeObjectURL(url);
    }

    private generateDeviceId(type: string): string {
        const existing = this.currentDesign().devices.filter((d) => d.type === type).length;
        return `${type}-${existing + 1}`;
    }

    private isValidPlantDesign(obj: unknown): obj is PlantDesign {
        const d = obj as PlantDesign;
        return (
            d != null &&
            typeof d.name === "string" &&
            Array.isArray(d.devices) &&
            Array.isArray(d.connections)
        );
    }
}

