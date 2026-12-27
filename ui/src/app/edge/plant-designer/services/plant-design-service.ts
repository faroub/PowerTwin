import { Injectable, signal, Signal } from "@angular/core";
import { JsonUtils } from "src/app/shared/utils/json/json-utils";
import { PlantDesign, PlantDevice, DeployStatus, DeviceType, createEmptyPlantDesign, createDevice, createConnection, DEVICE_TYPE_REGISTRY, } from "../models/plant-design";

/**
 * Service for saving, loading, and managing plant designs. Designs are persisted as JSON files via the browser's file
 * API.
 */
@Injectable({ providedIn: "root" })
export class PlantDesignService {
    private readonly currentDesign = signal<PlantDesign>(createEmptyPlantDesign("New Plant"));

    /** The current design as a read-only signal. */
    public get design(): Signal<PlantDesign> {
        return this.currentDesign;
    }

    public getDesign(): PlantDesign {
        return this.currentDesign();
    }

    public setDesign(design: PlantDesign): void {
        this.currentDesign.set(design);
    }

    public newDesign(name: string): void {
        this.currentDesign.set(createEmptyPlantDesign(name));
    }

    public addDevice(type: DeviceType, x: number, y: number): void {
        const id = this.generateDeviceId(type);
        const device = createDevice(id, type, x, y);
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
            devices: this.currentDesign().devices.map((d) => (d.id === deviceId ? { ...d, ...updates } : d)),
            updatedAt: new Date().toISOString(),
        });
    }

    public updateConnectionLabel(connectionId: string, label: string): void {
        this.currentDesign.set({
            ...this.currentDesign(),
            connections: this.currentDesign().connections.map((c) => (c.id === connectionId ? { ...c, label } : c)),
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
            devices: this.currentDesign().devices.map((d) => (d.id === deviceId ? { ...d, componentId } : d)),
            updatedAt: new Date().toISOString(),
        });
    }

    public setAllDeployStatus(status: DeployStatus, error: string | null = null): void {
        this.currentDesign.set({
            ...this.currentDesign(),
            devices: this.currentDesign().devices.map((d) => ({ ...d, deployStatus: status, deployError: error })),
            updatedAt: new Date().toISOString(),
        });
    }

    public addConnection(sourceDeviceId: string, targetDeviceId: string): void {
        const id = this.generateConnectionId();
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

    private generateDeviceId(type: DeviceType): string {
        const maxIndex = this.maxIdIndex(
            this.currentDesign()
                .devices.filter((d) => d.type === type)
                .map((d) => d.id),
        );
        return `${type}-${maxIndex + 1}`;
    }

    private generateConnectionId(): string {
        const maxIndex = this.maxIdIndex(this.currentDesign().connections.map((c) => c.id));
        return `conn-${maxIndex + 1}`;
    }

    /**
     * Extracts the highest numeric suffix (e.g. "battery-2" -> 2) from the given IDs, so that new IDs stay unique even
     * after elements were removed.
     */
    private maxIdIndex(ids: readonly string[]): number {
        let max = 0;
        for (const id of ids) {
            const match = /(\d+)$/.exec(id)?.[1];
            if (match != null) {
                max = Math.max(max, Number(match));
            }
        }
        return max;
    }

    private isValidPlantDesign(obj: unknown): obj is PlantDesign {
        const d = obj as PlantDesign;
        if (d == null || typeof d.name !== "string" || d.name === "") {
            return false;
        }
        if (!Array.isArray(d.devices) || !Array.isArray(d.connections)) {
            return false;
        }

        const deviceIds = new Set<string>();
        const validTypes = new Set(DEVICE_TYPE_REGISTRY.map((info) => info.type));
        for (const device of d.devices) {
            if (
                typeof device.id !== "string" ||
                device.id === "" ||
                deviceIds.has(device.id) ||
                typeof device.type !== "string" ||
                !validTypes.has(device.type) ||
                typeof device.properties !== "object" ||
                device.properties == null ||
                Array.isArray(device.properties)
            ) {
                return false;
            }
            deviceIds.add(device.id);
        }

        for (const connection of d.connections) {
            if (
                typeof connection.id !== "string" ||
                connection.id === "" ||
                typeof connection.sourceDeviceId !== "string" ||
                typeof connection.targetDeviceId !== "string" ||
                !deviceIds.has(connection.sourceDeviceId) ||
                !deviceIds.has(connection.targetDeviceId)
            ) {
                return false;
            }
        }

        return true;
    }
}
