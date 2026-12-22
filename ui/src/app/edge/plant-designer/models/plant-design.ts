export interface PlantDesign {
    readonly name: string;
    readonly description: string;
    readonly devices: PlantDevice[];
    readonly connections: PlantConnection[];
    readonly createdAt: string;
    readonly updatedAt: string;
}

export type DeployStatus = "idle" | "deploying" | "success" | "failed";

export interface PlantDevice {
    readonly id: string;
    readonly type: DeviceType;
    readonly vendor: string;
    readonly model: string;
    readonly x: number;
    readonly y: number;
    readonly width: number;
    readonly height: number;
    readonly properties: { [key: string]: string | number | boolean };
    readonly componentId: string | null;
    readonly deployStatus: DeployStatus;
    readonly deployError: string | null;
}

export interface PlantConnection {
    readonly id: string;
    readonly sourceDeviceId: string;
    readonly targetDeviceId: string;
    readonly label: string;
}

export enum DeviceType {
    INVERTER = "inverter",
    BATTERY = "battery",
    TRANSFORMER = "transformer",
    AC_COMBINER = "ac-combiner",
    POI = "poi",
    METER = "meter",
    RTU = "rtu",
    CONTROLLER_L1 = "controller-l1",
    CONTROLLER_L2 = "controller-l2",
}

export interface DeviceTypeInfo {
    readonly type: DeviceType;
    readonly label: string;
    readonly icon: string;
    readonly color: string;
    readonly edgeFactoryPid: string | null;
    readonly defaultProperties: { [key: string]: string | number | boolean };
    readonly width: number;
    readonly height: number;
}

export const DEVICE_TYPE_REGISTRY: DeviceTypeInfo[] = [
    {
        type: DeviceType.BATTERY,
        label: "Battery (ESS)",
        icon: "battery-charging-outline",
        color: "#4ade80",
        edgeFactoryPid: "Simulator.EssSymmetric.Reacting",
        defaultProperties: {
            capacity: 10000,
            maxPower: 10000,
        },
        width: 120,
        height: 80,
    },
    {
        type: DeviceType.INVERTER,
        label: "Inverter",
        icon: "flash-outline",
        color: "#38bdf8",
        edgeFactoryPid: null,
        defaultProperties: {},
        width: 120,
        height: 80,
    },
    {
        type: DeviceType.TRANSFORMER,
        label: "Transformer",
        icon: "swap-horizontal-outline",
        color: "#94a3b8",
        edgeFactoryPid: null,
        defaultProperties: {},
        width: 120,
        height: 80,
    },
    {
        type: DeviceType.AC_COMBINER,
        label: "AC Combiner",
        icon: "git-merge-outline",
        color: "#fbbf24",
        edgeFactoryPid: null,
        defaultProperties: {},
        width: 120,
        height: 80,
    },
    {
        type: DeviceType.POI,
        label: "POI (Grid Connection)",
        icon: "flash-outline",
        color: "#f87171",
        edgeFactoryPid: "Simulator.GridMeter.Acting",
        defaultProperties: {},
        width: 120,
        height: 80,
    },
    {
        type: DeviceType.METER,
        label: "Meter",
        icon: "speedometer-outline",
        color: "#c084fc",
        edgeFactoryPid: null,
        defaultProperties: {},
        width: 100,
        height: 70,
    },
    {
        type: DeviceType.RTU,
        label: "RTU",
        icon: "radio-outline",
        color: "#fb923c",
        edgeFactoryPid: null,
        defaultProperties: {},
        width: 100,
        height: 70,
    },
    {
        type: DeviceType.CONTROLLER_L1,
        label: "Controller L1 (Plant)",
        icon: "settings-outline",
        color: "#6366f1",
        edgeFactoryPid: "Controller.Symmetric.Balancing",
        defaultProperties: {
            targetGridSetpoint: 0,
        },
        width: 140,
        height: 90,
    },
    {
        type: DeviceType.CONTROLLER_L2,
        label: "Controller L2 (Device)",
        icon: "slider-horizontal-outline",
        color: "#a855f7",
        edgeFactoryPid: "Controller.Ess.FixActivePower",
        defaultProperties: {
            mode: "MANUAL_ON",
            power: -2500,
        },
        width: 140,
        height: 90,
    },
];

export function getDeviceTypeInfo(type: DeviceType): DeviceTypeInfo {
    const info = DEVICE_TYPE_REGISTRY.find((d) => d.type === type);
    if (info == null) {
        throw new Error(`Unknown device type: ${type}`);
    }
    return info;
}

export function createEmptyPlantDesign(name: string): PlantDesign {
    const now = new Date().toISOString();
    return {
        name,
        description: "",
        devices: [],
        connections: [],
        createdAt: now,
        updatedAt: now,
    };
}

/**
 * Creates a new device.
 *
 * @param id Unique device ID, e.g. "battery-1"
 * @param type The device type; determines size, defaults and Edge mapping
 * @param x Canvas x position
 * @param y Canvas y position
 * @param properties Optional property overrides, merged over the device type defaults
 */
export function createDevice(
    id: string,
    type: DeviceType,
    x: number,
    y: number,
    properties?: { [key: string]: string | number | boolean },
): PlantDevice {
    const info = getDeviceTypeInfo(type);
    return {
        id,
        type,
        vendor: "",
        model: "",
        x,
        y,
        width: info.width,
        height: info.height,
        properties: { ...info.defaultProperties, ...properties },
        componentId: null,
        deployStatus: "idle",
        deployError: null,
    };
}

export function createConnection(
    id: string,
    sourceDeviceId: string,
    targetDeviceId: string,
    label: string,
): PlantConnection {
    return {
        id,
        sourceDeviceId,
        targetDeviceId,
        label,
    };
}
