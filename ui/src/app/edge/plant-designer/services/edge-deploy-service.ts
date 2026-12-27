import { Injectable } from "@angular/core";
import { JsonrpcRequest } from "src/app/shared/jsonrpc/base";
import { CreateComponentConfigRequest } from "src/app/shared/jsonrpc/request/createComponentConfigRequest";
import { DeleteComponentConfigRequest } from "src/app/shared/jsonrpc/request/deleteComponentConfigRequest";
import { UpdateComponentConfigRequest } from "src/app/shared/jsonrpc/request/updateComponentConfigRequest";
import { PlantDesign, PlantDevice, DeviceType, getDeviceTypeInfo } from "../models/plant-design";

/** Device properties whose value references another device of the design (JSON-RPC property names). */
const REFERENCE_PROPERTIES = ["ess.id", "meter.id"];

/** One request to send to the Edge plus the Edge component ID it refers to. */
export interface DeployEntry {
    readonly request: JsonrpcRequest;
    readonly componentId: string;
}

/**
 * Result of {@link EdgeDeployService.deployRequests}: the JSON-RPC requests to send, plus a mapping from device ID to
 * the Edge component ID used for it.
 */
export interface DeployResult {
    readonly entries: readonly DeployEntry[];
    readonly deviceComponentIds: ReadonlyMap<string, string>;
}

/**
 * Maps a PlantDesign to OpenEMS Edge component configurations.
 *
 * Each device type is translated into one Edge OSGi component configuration (factory PID + properties). Devices that
 * already have a component ID from a previous deployment are updated instead of re-created. The resulting JSON-RPC
 * requests (createComponentConfig / updateComponentConfig) can be sent to the Edge via the Websocket service.
 */
@Injectable({ providedIn: "root" })
export class EdgeDeployService {
    /**
     * Converts a PlantDesign into a list of JSON-RPC requests that create or update Edge components to match the
     * design.
     *
     * Component IDs are derived deterministically from the device IDs, so a repeated deployment updates the same
     * components instead of creating duplicates. Device references in controller properties (e.g. ess.id) are resolved
     * to the referenced device's component ID; references to devices without an Edge mapping are rejected with an
     * error.
     *
     * @param design The plant design to deploy
     * @returns JSON-RPC requests to deploy the design, plus device-to-component ID mapping
     * @throws Error if a controller property references a device that has no Edge component
     */
    public deployRequests(design: PlantDesign): DeployResult {
        const deviceComponentIds = this.buildComponentIdMap(design);
        const entries: DeployEntry[] = [];

        for (const device of design.devices) {
            const componentId = deviceComponentIds.get(device.id);
            if (componentId == null) {
                continue;
            }
            const factoryPid = getDeviceTypeInfo(device.type).edgeFactoryPid;
            // The map only contains devices with a factory PID
            if (factoryPid == null) {
                continue;
            }
            const properties = this.buildComponentProperties(device, design, deviceComponentIds);
            // Never send an "id" property — the component id is carried by the request itself.
            const filteredProperties = Object.fromEntries(
                Object.entries(properties).filter(([name]) => name !== "id"),
            );

            if (device.componentId != null) {
                entries.push({
                    request: new UpdateComponentConfigRequest({
                        componentId,
                        properties: Object.entries(filteredProperties).map(([name, value]) => ({ name, value })),
                    }),
                    componentId,
                });
            } else {
                entries.push({
                    request: new CreateComponentConfigRequest({
                        factoryPid,
                        properties: [
                            { name: "id", value: componentId },
                            ...Object.entries(filteredProperties).map(([name, value]) => ({ name, value })),
                        ],
                    }),
                    componentId,
                });
            }
        }

        return { entries, deviceComponentIds };
    }

    /**
     * Generates deleteComponentConfig requests for the given component IDs. Used for rollback of components that were
     * actually created before a deploy failed.
     */
    public rollbackRequests(componentIds: readonly string[]): JsonrpcRequest[] {
        return componentIds.map((componentId) => new DeleteComponentConfigRequest({ componentId }));
    }

    /** Generates a deleteComponentConfig request for a given component ID. */
    public deleteRequest(componentId: string): JsonrpcRequest {
        return new DeleteComponentConfigRequest({ componentId });
    }

    /**
     * Maps every device with an Edge factory PID to a component ID. Existing component IDs from previous deployments
     * are kept. New component IDs are derived deterministically using a monotonic counter per device-type prefix, so
     * devices whose IDs share a trailing digit (e.g. "battery-0" and "battery-1") no longer collide.
     */
    private buildComponentIdMap(design: PlantDesign): Map<string, string> {
        const deviceComponentIds = new Map<string, string>();
        const typeCounters = new Map<string, number>();
        for (const device of design.devices) {
            const info = getDeviceTypeInfo(device.type);
            if (info.edgeFactoryPid == null) {
                continue;
            }
            deviceComponentIds.set(device.id, device.componentId ?? this.generateComponentId(device, typeCounters));
        }
        return deviceComponentIds;
    }

    private generateComponentId(device: PlantDevice, typeCounters: Map<string, number>): string {
        const prefix = this.getComponentPrefix(device.type);
        const next = (typeCounters.get(prefix) ?? 0) + 1;
        typeCounters.set(prefix, next);
        return `${prefix}${next - 1}`;
    }

    private getComponentPrefix(type: DeviceType): string {
        switch (type) {
            case DeviceType.BATTERY:
                return "ess";
            case DeviceType.POI:
                return "meter";
            case DeviceType.METER:
                return "meter";
            case DeviceType.CONTROLLER_L1:
                return "ctrlBalancing";
            case DeviceType.CONTROLLER_L2:
                return "ctrlFixActivePower";
            case DeviceType.INVERTER:
                return "inverter";
            case DeviceType.TRANSFORMER:
                return "transformer";
            case DeviceType.AC_COMBINER:
                return "acCombiner";
            case DeviceType.RTU:
                return "rtu";
            default:
                return "device";
        }
    }

    private buildComponentProperties(
        device: PlantDevice,
        design: PlantDesign,
        deviceComponentIds: ReadonlyMap<string, string>,
    ): { [name: string]: string | number | boolean } {
        const properties: { [name: string]: string | number | boolean } = {};

        for (const [name, value] of Object.entries(device.properties)) {
            // Resolve references to other devices of the design (e.g. "ess.id")
            if (REFERENCE_PROPERTIES.includes(name)) {
                const reference = String(value);
                const isDesignDevice = design.devices.some((d) => d.id === reference);
                const resolvedComponentId = deviceComponentIds.get(reference);
                if (isDesignDevice && resolvedComponentId == null) {
                    throw new Error(
                        `Device "${device.id}" references device "${reference}", which has no Edge component`,
                    );
                }
                if (resolvedComponentId != null) {
                    properties[name] = resolvedComponentId;
                    continue;
                }
            }
            properties[name] = value;
        }

        return properties;
    }
}
