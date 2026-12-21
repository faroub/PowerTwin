import { CreateComponentConfigRequest } from "src/app/shared/jsonrpc/request/createComponentConfigRequest";
import { DeleteComponentConfigRequest } from "src/app/shared/jsonrpc/request/deleteComponentConfigRequest";
import { UpdateComponentConfigRequest } from "src/app/shared/jsonrpc/request/updateComponentConfigRequest";
import {
    PlantDesign,
    DeviceType,
    createEmptyPlantDesign,
    createDevice,
} from "../models/plant-design";
import { EdgeDeployService } from "./edge-deploy-service";

describe("EdgeDeployService", () => {
    let service: EdgeDeployService;

    beforeEach(() => {
        service = new EdgeDeployService();
    });

    describe("#deployRequests", () => {
        it("should return an empty array for a design with no devices", () => {
            const design: PlantDesign = createEmptyPlantDesign("Empty");
            const requests = service.deployRequests(design);
            expect(requests).toEqual([]);
        });

        it("should return an empty array for devices without a factory PID", () => {
            const design: PlantDesign = {
                ...createEmptyPlantDesign("No Edge Devices"),
                devices: [createDevice("inv-1", DeviceType.INVERTER, 0, 0)],
            };
            const requests = service.deployRequests(design);
            expect(requests).toEqual([]);
        });

        it("should create a createComponentConfig request for a battery", () => {
            const design: PlantDesign = {
                ...createEmptyPlantDesign("Battery Plant"),
                devices: [createDevice("bat-1", DeviceType.BATTERY, 0, 0)],
            };
            const requests = service.deployRequests(design);
            expect(requests).toHaveLength(2); // create + update

            const createReq = requests[0] as CreateComponentConfigRequest;
            expect(createReq.method).toEqual("createComponentConfig");
            expect(createReq.params.factoryPid).toEqual("Simulator.EssSymmetric.Reacting");
            expect(createReq.params.properties).toContainEqual({ name: "id", value: "ess0" });
            expect(createReq.params.properties).toContainEqual({ name: "capacity", value: 10000 });
            expect(createReq.params.properties).toContainEqual({ name: "maxPower", value: 10000 });
        });

        it("should create a createComponentConfig request for a POI", () => {
            const design: PlantDesign = {
                ...createEmptyPlantDesign("POI Plant"),
                devices: [createDevice("poi-1", DeviceType.POI, 0, 0)],
            };
            const requests = service.deployRequests(design);
            expect(requests).toHaveLength(2);

            const createReq = requests[0] as CreateComponentConfigRequest;
            expect(createReq.params.factoryPid).toEqual("Simulator.GridMeter.Acting");
            expect(createReq.params.properties).toContainEqual({ name: "id", value: "meter0" });
        });

        it("should create requests for multiple devices with unique component ids", () => {
            const design: PlantDesign = {
                ...createEmptyPlantDesign("Multi Device"),
                devices: [
                    createDevice("bat-1", DeviceType.BATTERY, 0, 0),
                    createDevice("poi-1", DeviceType.POI, 100, 100),
                    createDevice("ctrl-1", DeviceType.CONTROLLER_L1, 200, 200),
                ],
            };
            const requests = service.deployRequests(design);
            // 3 devices × 2 passes (create + update) = 6 requests
            expect(requests).toHaveLength(6);

            const createRequests = requests.filter((r) => r.method === "createComponentConfig");
            expect(createRequests).toHaveLength(3);

            const componentIds = createRequests.map((r) => (r as CreateComponentConfigRequest).params.properties.find((p) => p.name === "id")?.value);
            expect(componentIds).toEqual(["ess0", "meter0", "ctrlBalancing0"]);
        });

        it("should generate create requests before update requests", () => {
            const design: PlantDesign = {
                ...createEmptyPlantDesign("Order Test"),
                devices: [createDevice("bat-1", DeviceType.BATTERY, 0, 0)],
            };
            const requests = service.deployRequests(design);
            expect(requests[0].method).toEqual("createComponentConfig");
            expect(requests[1].method).toEqual("updateComponentConfig");
        });

        it("should resolve ess.id reference to the battery's component id in controller L2", () => {
            const design: PlantDesign = {
                ...createEmptyPlantDesign("Controller Ref"),
                devices: [
                    createDevice("bat-1", DeviceType.BATTERY, 0, 0),
                    createDevice("ctrl-1", DeviceType.CONTROLLER_L2, 200, 200, {
                        ...createDevice("ctrl-1", DeviceType.CONTROLLER_L2, 200, 200).properties,
                        "ess.id": "bat-1",
                    }),
                ],
            };
            const requests = service.deployRequests(design);
            const updateRequests = requests.filter((r) => r.method === "updateComponentConfig") as UpdateComponentConfigRequest[];

            const ctrlUpdate = updateRequests.find((r) =>
                r.params.properties.some((p) => p.name === "id" && p.value === "ctrlFixActivePower0"),
            );
            expect(ctrlUpdate).toBeDefined();
            expect(ctrlUpdate.params.properties).toContainEqual({ name: "ess.id", value: "ess0" });
        });

        it("should resolve meter_id reference to the POI's component id", () => {
            const design: PlantDesign = {
                ...createEmptyPlantDesign("Meter Ref"),
                devices: [
                    createDevice("poi-1", DeviceType.POI, 0, 0),
                    createDevice("ctrl-1", DeviceType.CONTROLLER_L1, 100, 100, {
                        ...createDevice("ctrl-1", DeviceType.CONTROLLER_L1, 100, 100).properties,
                        meter_id: "poi-1",
                    }),
                ],
            };
            const requests = service.deployRequests(design);
            const updateRequests = requests.filter((r) => r.method === "updateComponentConfig") as UpdateComponentConfigRequest[];

            const ctrlUpdate = updateRequests.find((r) =>
                r.params.properties.some((p) => p.name === "id" && p.value === "ctrlBalancing0"),
            );
            expect(ctrlUpdate).toBeDefined();
            expect(ctrlUpdate.params.properties).toContainEqual({ name: "meter_id", value: "meter0" });
        });

        it("should include default properties in the create request", () => {
            const design: PlantDesign = {
                ...createEmptyPlantDesign("Defaults"),
                devices: [createDevice("ctrl-1", DeviceType.CONTROLLER_L1, 0, 0)],
            };
            const requests = service.deployRequests(design);
            const createReq = requests[0] as CreateComponentConfigRequest;
            expect(createReq.params.properties).toContainEqual({ name: "targetGridSetpoint", value: 0 });
        });

        it("should keep device-specific properties that are not defaults", () => {
            const design: PlantDesign = {
                ...createEmptyPlantDesign("Custom Props"),
                devices: [
                    createDevice("bat-1", DeviceType.BATTERY, 0, 0, { capacity: 50000, maxPower: 25000 }),
                ],
            };
            const requests = service.deployRequests(design);
            const createReq = requests[0] as CreateComponentConfigRequest;
            expect(createReq.params.properties).toContainEqual({ name: "capacity", value: 50000 });
            expect(createReq.params.properties).toContainEqual({ name: "maxPower", value: 25000 });
        });

        it("should return a device-to-component id mapping", () => {
            const design: PlantDesign = {
                ...createEmptyPlantDesign("Mapping"),
                devices: [
                    createDevice("bat-1", DeviceType.BATTERY, 0, 0),
                    createDevice("poi-1", DeviceType.POI, 100, 100),
                ],
            };
            const result = service.deployRequests(design);
            expect(result.deviceComponentIds.get("bat-1")).toEqual("ess0");
            expect(result.deviceComponentIds.get("poi-1")).toEqual("meter0");
        });
    });

    describe("#deleteRequest", () => {
        it("should create a deleteComponentConfig request", () => {
            const request = service.deleteRequest("ess0");
            expect(request.method).toEqual("deleteComponentConfig");
            expect((request as any).params.componentId).toEqual("ess0");
        });
    });

    describe("#rollbackRequests", () => {
        it("should create a deleteComponentConfig request for each component id", () => {
            const deviceComponentIds = new Map<string, string>([
                ["bat-1", "ess0"],
                ["poi-1", "meter0"],
            ]);
            const requests = service.rollbackRequests(deviceComponentIds);
            expect(requests).toHaveLength(2);
            expect((requests[0] as DeleteComponentConfigRequest).params.componentId).toEqual("ess0");
            expect((requests[1] as DeleteComponentConfigRequest).params.componentId).toEqual("meter0");
        });

        it("should return an empty array for an empty mapping", () => {
            const requests = service.rollbackRequests(new Map<string, string>());
            expect(requests).toEqual([]);
        });
    });
});
