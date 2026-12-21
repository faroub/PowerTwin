import { Injectable } from "@angular/core";
import { JsonrpcRequest } from "src/app/shared/jsonrpc/base";
import { CreateComponentConfigRequest } from "src/app/shared/jsonrpc/request/createComponentConfigRequest";
import { DeleteComponentConfigRequest } from "src/app/shared/jsonrpc/request/deleteComponentConfigRequest";
import { UpdateComponentConfigRequest } from "src/app/shared/jsonrpc/request/updateComponentConfigRequest";
import { PlantDesign, PlantDevice, DeviceType, getDeviceTypeInfo } from "../models/plant-design";

/**
 * Result of {@link EdgeDeployService.deployRequests}: the JSON-RPC requests to send
 * plus a mapping from device ID to the Edge component ID that will be created for it.
 */
export interface DeployResult {
    readonly requests: JsonrpcRequest[];
    readonly deviceComponentIds: ReadonlyMap<string, string>;
}

/**
 * Maps a PlantDesign to OpenEMS Edge component configurations.
 *
 * Each device type is translated into one or more Edge OSGi component
 * configurations (factory PIDs + properties). The resulting JSON-RPC
 * requests (createComponentConfig / updateComponentConfig /
 * deleteComponentConfig) can be sent to the Edge via the Websocket service.
 */
@Injectable({ providedIn: "root" })
export class EdgeDeployService {
    private nextComponentIndex = 0;

    /**
     * Converts a PlantDesign into a list of JSON-RPC requests that create or
     * update Edge components to match the design.
     *
     * Devices that map to an Edge factory PID generate a createComponentConfig
     * request. Controller devices (L1/L2) additionally reference other devices
     * via their properties (e.g. ess.id, meter_id) which are resolved to the
     * target device's component ID.
     *
     * @param design The plant design to deploy
     * @returns JSON-RPC requests to deploy the design, plus device-to-component ID mapping
     */
    public deployRequests(design: PlantDesign): DeployResult {
        const requests: JsonrpcRequest[] = [];
        const deviceComponentIds = new Map<string, string>();

        // First pass: create components for all devices that map to a factory
        for (const device of design.devices) {
            const info = getDeviceTypeInfo(device.type);
            if (info.edgeFactoryPid == null) {
                continue;
            }

            const componentId = this.generateComponentId(device.type);
            deviceComponentIds.set(device.id, componentId);

            const properties = this.buildComponentProperties(device, deviceComponentIds);
            requests.push(
                new CreateComponentConfigRequest({
                    factoryPid: info.edgeFactoryPid,
                    properties: [
                        { name: "id", value: componentId },
                        ...Object.entries(properties).map(([name, value]) => ({ name, value })),
                    ],
                }),
            );
        }

        // Second pass: update components for devices whose properties reference
        // other devices (e.g. controller L1/L2 referencing battery/meter IDs)
        for (const device of design.devices) {
            const componentId = deviceComponentIds.get(device.id);
            if (componentId == null) {
                continue;
            }

            const info = getDeviceTypeInfo(device.type);
            if (info.edgeFactoryPid == null) {
                continue;
            }

            const properties = this.buildComponentProperties(device, deviceComponentIds);
            requests.push(
                new UpdateComponentConfigRequest({
                    componentId,
                    properties: Object.entries(properties).map(([name, value]) => ({ name, value })),
                }),
            );
        }

        return { requests, deviceComponentIds };
    }

    /**
     * Generates deleteComponentConfig requests for all deployed component IDs.
     * Used for rollback when a deploy fails partway through.
     */
    public rollbackRequests(deviceComponentIds: ReadonlyMap<string, string>): JsonrpcRequest[] {
        const requests: JsonrpcRequest[] = [];
        for (const componentId of deviceComponentIds.values()) {
            requests.push(new DeleteComponentConfigRequest({ componentId }));
        }
        return requests;
    }

    /**
     * Generates a deleteComponentConfig request for a given component ID.
     */
    public deleteRequest(componentId: string): JsonrpcRequest {
        return new DeleteComponentConfigRequest({ componentId });
    }

    private generateComponentId(type: DeviceType): string {
        const prefix = this.getComponentPrefix(type);
        const index = this.nextComponentIndex++;
        return `${prefix}${index}`;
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
        deviceComponentIds: Map<string, string>,
    ): { [name: string]: string | number | boolean } {
        const properties: { [name: string]: string | number | boolean } = {};

        for (const [name, value] of Object.entries(device.properties)) {
            // Resolve device ID references (e.g. "ess.id" pointing to another device)
            if (name === "ess.id" || name === "meter_id" || name === "ess_id") {
                const refDeviceId = String(value);
                const resolvedComponentId = deviceComponentIds.get(refDeviceId);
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
