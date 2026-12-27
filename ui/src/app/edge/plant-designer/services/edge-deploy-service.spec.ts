import { JsonrpcRequest } from "src/app/shared/jsonrpc/base";
import { CreateComponentConfigRequest } from "src/app/shared/jsonrpc/request/createComponentConfigRequest";
import { DeleteComponentConfigRequest } from "src/app/shared/jsonrpc/request/deleteComponentConfigRequest";
import { UpdateComponentConfigRequest } from "src/app/shared/jsonrpc/request/updateComponentConfigRequest";
import { PlantDesign, PlantDevice, DeviceType, createEmptyPlantDesign, createDevice, createConnection } from "../models/plant-design";
import { EdgeDeployService } from "./edge-deploy-service";

const designWith = (...devices: PlantDevice[]): PlantDesign => ({
    ...createEmptyPlantDesign("Test Plant"),
    devices: [...devices],
});

const propertiesOf = (request: JsonrpcRequest): readonly { name: string; value: unknown }[] => {
    if (request instanceof CreateComponentConfigRequest) {
        return request.params.properties;
    }
    if (request instanceof UpdateComponentConfigRequest) {
        return request.params.properties;
    }
    return [];
};

const propertyValue = (request: JsonrpcRequest, name: string): unknown =>
    propertiesOf(request).find((p) => p.name === name)?.value;

describe("EdgeDeployService", () => {
    let service: EdgeDeployService;

    beforeEach(() => {
        service = new EdgeDeployService();
    });

    describe("#deployRequests", () => {
        it("should return no entries for a design with no devices", () => {
            const result = service.deployRequests(createEmptyPlantDesign("Empty"));
            expect(result.entries).toEqual([]);
            expect(result.deviceComponentIds.size).toEqual(0);
        });

        it("should return no entries for devices without a factory PID", () => {
            const design = designWith(createDevice("inv-1", DeviceType.INVERTER, 0, 0));
            const result = service.deployRequests(design);
            expect(result.entries).toEqual([]);
            expect(result.deviceComponentIds.size).toEqual(0);
        });

        it("should create a createComponentConfig request for a battery", () => {
            const design = designWith(createDevice("bat-1", DeviceType.BATTERY, 0, 0));
            const result = service.deployRequests(design);

            expect(result.entries.length).toEqual(1);
            const request = result.entries[0].request as CreateComponentConfigRequest;
            expect(request.method).toEqual("createComponentConfig");
            expect(request.params.factoryPid).toEqual("Simulator.EssSymmetric.Reacting");
            expect(propertyValue(request, "id")).toEqual("ess0");
            expect(propertyValue(request, "capacity")).toEqual(10000);
            expect(propertyValue(request, "maxPower")).toEqual(10000);
            expect(result.entries[0].componentId).toEqual("ess0");
        });

        it("should create a createComponentConfig request for a POI", () => {
            const design = designWith(createDevice("poi-1", DeviceType.POI, 0, 0));
            const result = service.deployRequests(design);

            expect(result.entries.length).toEqual(1);
            const request = result.entries[0].request as CreateComponentConfigRequest;
            expect(request.params.factoryPid).toEqual("Simulator.GridMeter.Acting");
            expect(propertyValue(request, "id")).toEqual("meter0");
        });

        it("should create requests for multiple devices with unique component ids", () => {
            const design = designWith(
                createDevice("bat-1", DeviceType.BATTERY, 0, 0),
                createDevice("poi-1", DeviceType.POI, 100, 100),
                createDevice("ctrl-1", DeviceType.CONTROLLER_L1, 200, 200),
            );
            const result = service.deployRequests(design);

            expect(result.entries.length).toEqual(3);
            expect(result.entries.map((e) => e.componentId)).toEqual(["ess0", "meter0", "ctrlBalancing0"]);
        });

        it("should update an existing component instead of re-creating it", () => {
            const design = designWith({
                ...createDevice("bat-1", DeviceType.BATTERY, 0, 0),
                componentId: "ess7",
            });
            const result = service.deployRequests(design);

            expect(result.entries.length).toEqual(1);
            const request = result.entries[0].request as UpdateComponentConfigRequest;
            expect(request.method).toEqual("updateComponentConfig");
            expect(request.params.componentId).toEqual("ess7");
            expect(result.entries[0].componentId).toEqual("ess7");
            expect(result.deviceComponentIds.get("bat-1")).toEqual("ess7");
        });

        it("should resolve ess.id reference to the battery's component id in controller L2", () => {
            const design = designWith(
                createDevice("bat-1", DeviceType.BATTERY, 0, 0),
                createDevice("ctrl-1", DeviceType.CONTROLLER_L2, 200, 200, { "ess.id": "bat-1" }),
            );
            const result = service.deployRequests(design);

            expect(propertyValue(result.entries[1].request, "ess.id")).toEqual("ess0");
        });

        it("should assign unique component ids per type even when device ids share a trailing digit", () => {
            const design = designWith(
                createDevice("bat-0", DeviceType.BATTERY, 0, 0),
                createDevice("bat-1", DeviceType.BATTERY, 100, 0),
                createDevice("bat-2", DeviceType.BATTERY, 200, 0),
            );
            const result = service.deployRequests(design);

            expect(result.entries.length).toEqual(3);
            expect(result.entries.map((e) => e.componentId)).toEqual(["ess0", "ess1", "ess2"]);
        });

        it("should exclude id from updateComponentConfig properties", () => {
            const design = designWith({
                ...createDevice("bat-1", DeviceType.BATTERY, 0, 0),
                componentId: "ess7",
                properties: { ...createDevice("bat-1", DeviceType.BATTERY, 0, 0).properties, id: "should-be-ignored" },
            });
            const result = service.deployRequests(design);

            expect(result.entries.length).toEqual(1);
            const request = result.entries[0].request as UpdateComponentConfigRequest;
            expect(request.method).toEqual("updateComponentConfig");
            expect(propertyValue(request, "id")).toBeUndefined();
        });

        it("should resolve meter.id reference to the POI's component id", () => {
            const design = designWith(
                createDevice("poi-1", DeviceType.POI, 0, 0),
                createDevice("ctrl-1", DeviceType.CONTROLLER_L1, 100, 100, { "meter.id": "poi-1" }),
            );
            const result = service.deployRequests(design);

            expect(propertyValue(result.entries[1].request, "meter.id")).toEqual("meter0");
        });

        it("should keep external component references unchanged", () => {
            const design = designWith(
                createDevice("ctrl-1", DeviceType.CONTROLLER_L2, 0, 0, { "ess.id": "essExternal" }),
            );
            const result = service.deployRequests(design);

            expect(propertyValue(result.entries[0].request, "ess.id")).toEqual("essExternal");
        });

        it("should throw for a reference to a device without an Edge component", () => {
            const design = designWith(
                createDevice("inv-1", DeviceType.INVERTER, 0, 0),
                createDevice("ctrl-1", DeviceType.CONTROLLER_L2, 100, 100, { "ess.id": "inv-1" }),
            );
            expect(() => service.deployRequests(design)).toThrowError(/inv-1/);
        });

        it("should include default properties in the create request", () => {
            const design = designWith(createDevice("ctrl-1", DeviceType.CONTROLLER_L1, 0, 0));
            const result = service.deployRequests(design);
            expect(propertyValue(result.entries[0].request, "targetGridSetpoint")).toEqual(0);
        });

        it("should keep device-specific properties that are not defaults", () => {
            const design = designWith(
                createDevice("bat-1", DeviceType.BATTERY, 0, 0, { capacity: 50000, maxPower: 25000 }),
            );
            const result = service.deployRequests(design);
            expect(propertyValue(result.entries[0].request, "capacity")).toEqual(50000);
            expect(propertyValue(result.entries[0].request, "maxPower")).toEqual(25000);
        });

        it("should return a device-to-component id mapping", () => {
            const design = designWith(
                createDevice("bat-1", DeviceType.BATTERY, 0, 0),
                createDevice("poi-1", DeviceType.POI, 100, 100),
            );
            const result = service.deployRequests(design);
            expect(result.deviceComponentIds.get("bat-1")).toEqual("ess0");
            expect(result.deviceComponentIds.get("poi-1")).toEqual("meter0");
        });
    });

    describe("#validateConnections", () => {
        const battery = createDevice("bat-1", DeviceType.BATTERY, 0, 0);
        const inverter = createDevice("inv-1", DeviceType.INVERTER, 100, 100);
        const transformer = createDevice("tra-1", DeviceType.TRANSFORMER, 200, 200);
        const poi = createDevice("poi-1", DeviceType.POI, 300, 300);
        const acCombiner = createDevice("ac-1", DeviceType.AC_COMBINER, 400, 400);
        const controller = createDevice("ctrl-1", DeviceType.CONTROLLER_L1, 500, 500);
        const meter = createDevice("met-1", DeviceType.METER, 600, 600);

        it("should allow valid physical energy connections", () => {
            const design = {
                ...createEmptyPlantDesign("Test"),
                devices: [battery, inverter, transformer, poi, acCombiner],
                connections: [
                    createConnection("c1", "bat-1", "inv-1", ""),
                    createConnection("c2", "inv-1", "poi-1", ""),
                    createConnection("c3", "poi-1", "tra-1", ""),
                    createConnection("c4", "bat-1", "ac-1", ""),
                    createConnection("c5", "ac-1", "poi-1", ""),
                ],
            };
            expect(() => service.validateConnections(design)).not.toThrow();
        });

        it("should allow logical/monitoring devices to connect to anything", () => {
            const design = {
                ...createEmptyPlantDesign("Test"),
                devices: [battery, controller, meter],
                connections: [
                    createConnection("c1", "ctrl-1", "bat-1", ""),
                    createConnection("c2", "met-1", "bat-1", ""),
                    createConnection("c3", "ctrl-1", "met-1", ""),
                ],
            };
            expect(() => service.validateConnections(design)).not.toThrow();
        });

        it("should reject invalid physical energy connections", () => {
            const design = {
                ...createEmptyPlantDesign("Test"),
                devices: [battery, transformer],
                connections: [createConnection("c1", "bat-1", "tra-1", "")],
            };
            let error: Error | null = null;
            try {
                service.validateConnections(design);
            } catch (e) {
                error = e as Error;
            }
            expect(error).not.toBeNull();
            expect(error!.message).toMatch(/not a valid energy-flow connection/);
        });

        it("should be direction-agnostic", () => {
            const design = {
                ...createEmptyPlantDesign("Test"),
                devices: [battery, transformer],
                connections: [createConnection("c1", "tra-1", "bat-1", "")],
            };
            let error: Error | null = null;
            try {
                service.validateConnections(design);
            } catch (e) {
                error = e as Error;
            }
            expect(error).not.toBeNull();
            expect(error!.message).toMatch(/not a valid energy-flow connection/);
        });
    });

    describe("#deleteRequest", () => {
        it("should create a deleteComponentConfig request", () => {
            const request = service.deleteRequest("ess0");
            expect(request.method).toEqual("deleteComponentConfig");
            expect((request as DeleteComponentConfigRequest).params.componentId).toEqual("ess0");
        });
    });

    describe("#rollbackRequests", () => {
        it("should create a deleteComponentConfig request for each component id", () => {
            const requests = service.rollbackRequests(["ess0", "meter0"]);
            expect(requests.length).toEqual(2);
            expect((requests[0] as DeleteComponentConfigRequest).params.componentId).toEqual("ess0");
            expect((requests[1] as DeleteComponentConfigRequest).params.componentId).toEqual("meter0");
        });

        it("should return an empty array for an empty list", () => {
            expect(service.rollbackRequests([])).toEqual([]);
        });
    });
});
