import { DeviceType } from "../models/plant-design";
import { PlantDesignService } from "./plant-design-service";

describe("PlantDesignService", () => {
    let service: PlantDesignService;

    beforeEach(() => {
        service = new PlantDesignService();
    });

    describe("#design", () => {
        it("should expose the initial empty design as a signal", () => {
            const design = service.design();
            expect(design.name).toEqual("New Plant");
            expect(design.description).toEqual("");
            expect(design.devices.length).toEqual(0);
            expect(design.connections.length).toEqual(0);
            expect(design.createdAt).toBeDefined();
            expect(design.updatedAt).toBeDefined();
        });
    });

    describe("#getDesign", () => {
        it("should return the initial empty design", () => {
            const design = service.getDesign();
            expect(design.name).toEqual("New Plant");
            expect(design.description).toEqual("");
            expect(design.devices).toEqual([]);
            expect(design.connections).toEqual([]);
            expect(design.createdAt).toBeDefined();
            expect(design.updatedAt).toBeDefined();
        });
    });

    describe("#newDesign", () => {
        it("should create a new empty design with the given name", () => {
            service.newDesign("Solar Plant");
            const design = service.getDesign();
            expect(design.name).toEqual("Solar Plant");
            expect(design.devices.length).toEqual(0);
            expect(design.connections.length).toEqual(0);
        });
    });

    describe("#addDevice", () => {
        it("should add a device with auto-generated id and given position", () => {
            service.addDevice(DeviceType.BATTERY, 100, 200);
            const design = service.getDesign();
            expect(design.devices.length).toEqual(1);
            const device = design.devices[0];
            expect(device.id).toEqual("battery-1");
            expect(device.type).toEqual(DeviceType.BATTERY);
            expect(device.x).toEqual(100);
            expect(device.y).toEqual(200);
            expect(device.width).toEqual(120);
            expect(device.height).toEqual(80);
            expect(device.properties).toEqual({ capacity: 10000, maxPower: 10000 });
        });

        it("should generate sequential ids for multiple devices of the same type", () => {
            service.addDevice(DeviceType.BATTERY, 0, 0);
            service.addDevice(DeviceType.BATTERY, 10, 10);
            const design = service.getDesign();
            expect(design.devices.length).toEqual(2);
            expect(design.devices[0].id).toEqual("battery-1");
            expect(design.devices[1].id).toEqual("battery-2");
        });

        it("should generate unique ids even after devices were removed", () => {
            service.addDevice(DeviceType.BATTERY, 0, 0);
            service.addDevice(DeviceType.BATTERY, 10, 10);
            service.removeDevice("battery-1");
            service.addDevice(DeviceType.BATTERY, 20, 20);
            const design = service.getDesign();
            expect(design.devices.map((d) => d.id)).toEqual(["battery-2", "battery-3"]);
        });

        it("should update updatedAt when adding a device", () => {
            const before = service.getDesign().updatedAt;
            service.addDevice(DeviceType.INVERTER, 0, 0);
            const after = service.getDesign().updatedAt;
            expect(after >= before).toBeTrue();
        });
    });

    describe("#removeDevice", () => {
        beforeEach(() => {
            service.addDevice(DeviceType.BATTERY, 0, 0);
            service.addDevice(DeviceType.POI, 100, 100);
            service.addConnection("battery-1", "poi-1");
        });

        it("should remove the device and all its connections", () => {
            service.removeDevice("battery-1");
            const design = service.getDesign();
            expect(design.devices.length).toEqual(1);
            expect(design.devices[0].id).toEqual("poi-1");
            expect(design.connections.length).toEqual(0);
        });

        it("should update updatedAt when removing a device", () => {
            const before = service.getDesign().updatedAt;
            service.removeDevice("battery-1");
            const after = service.getDesign().updatedAt;
            expect(after >= before).toBeTrue();
        });

        it("should not throw when removing a non-existent device", () => {
            expect(() => service.removeDevice("non-existent")).not.toThrow();
            const design = service.getDesign();
            expect(design.devices.length).toEqual(2);
        });
    });

    describe("#updateDevice", () => {
        beforeEach(() => {
            service.addDevice(DeviceType.BATTERY, 0, 0);
        });

        it("should update device properties", () => {
            service.updateDevice("battery-1", { x: 500, y: 600, vendor: "TestVendor" });
            const design = service.getDesign();
            const device = design.devices[0];
            expect(device.x).toEqual(500);
            expect(device.y).toEqual(600);
            expect(device.vendor).toEqual("TestVendor");
        });

        it("should update updatedAt when updating a device", () => {
            const before = service.getDesign().updatedAt;
            service.updateDevice("battery-1", { x: 10 });
            const after = service.getDesign().updatedAt;
            expect(after >= before).toBeTrue();
        });

        it("should not throw when updating a non-existent device", () => {
            expect(() => service.updateDevice("non-existent", { x: 10 })).not.toThrow();
            const design = service.getDesign();
            expect(design.devices.length).toEqual(1);
            expect(design.devices[0].x).toEqual(0);
        });
    });

    describe("#addConnection", () => {
        beforeEach(() => {
            service.addDevice(DeviceType.BATTERY, 0, 0);
            service.addDevice(DeviceType.POI, 100, 100);
        });

        it("should add a connection between two devices", () => {
            service.addConnection("battery-1", "poi-1");
            const design = service.getDesign();
            expect(design.connections.length).toEqual(1);
            expect(design.connections[0].id).toEqual("conn-1");
            expect(design.connections[0].sourceDeviceId).toEqual("battery-1");
            expect(design.connections[0].targetDeviceId).toEqual("poi-1");
            expect(design.connections[0].label).toEqual("");
        });

        it("should generate sequential connection ids", () => {
            service.addConnection("battery-1", "poi-1");
            service.addConnection("poi-1", "battery-1");
            const design = service.getDesign();
            expect(design.connections.length).toEqual(2);
            expect(design.connections[0].id).toEqual("conn-1");
            expect(design.connections[1].id).toEqual("conn-2");
        });

        it("should generate unique ids even after connections were removed", () => {
            service.addConnection("battery-1", "poi-1");
            service.addConnection("poi-1", "battery-1");
            service.removeConnection("conn-1");
            service.addConnection("battery-1", "poi-1");
            const design = service.getDesign();
            expect(design.connections.map((c) => c.id)).toEqual(["conn-2", "conn-3"]);
        });
    });

    describe("#removeConnection", () => {
        beforeEach(() => {
            service.addDevice(DeviceType.BATTERY, 0, 0);
            service.addDevice(DeviceType.POI, 100, 100);
            service.addConnection("battery-1", "poi-1");
        });

        it("should remove the connection by id", () => {
            service.removeConnection("conn-1");
            const design = service.getDesign();
            expect(design.connections.length).toEqual(0);
        });

        it("should not throw when removing a non-existent connection", () => {
            expect(() => service.removeConnection("non-existent")).not.toThrow();
            const design = service.getDesign();
            expect(design.connections.length).toEqual(1);
        });
    });

    describe("#updateConnectionLabel", () => {
        beforeEach(() => {
            service.addDevice(DeviceType.BATTERY, 0, 0);
            service.addDevice(DeviceType.POI, 100, 100);
            service.addConnection("battery-1", "poi-1");
        });

        it("should update the label of a connection", () => {
            service.updateConnectionLabel("conn-1", "Main busbar");
            const design = service.getDesign();
            expect(design.connections[0].label).toEqual("Main busbar");
        });

        it("should update updatedAt", () => {
            const before = service.getDesign().updatedAt;
            service.updateConnectionLabel("conn-1", "Main busbar");
            const after = service.getDesign().updatedAt;
            expect(after >= before).toBeTrue();
        });

        it("should not throw for an unknown connection id", () => {
            expect(() => service.updateConnectionLabel("non-existent", "Label")).not.toThrow();
            expect(service.getDesign().connections[0].label).toEqual("");
        });
    });

    describe("#updateDesignMeta", () => {
        it("should update name and description", () => {
            service.updateDesignMeta("My Plant", "A test plant");
            const design = service.getDesign();
            expect(design.name).toEqual("My Plant");
            expect(design.description).toEqual("A test plant");
        });

        it("should update updatedAt", () => {
            const before = service.getDesign().updatedAt;
            service.updateDesignMeta("Name", "Desc");
            const after = service.getDesign().updatedAt;
            expect(after >= before).toBeTrue();
        });
    });

    describe("#exportToJson", () => {
        it("should export the current design as formatted JSON", () => {
            service.newDesign("Export Test");
            service.addDevice(DeviceType.INVERTER, 10, 20);
            const json = service.exportToJson();
            const parsed = JSON.parse(json);
            expect(parsed.name).toEqual("Export Test");
            expect(parsed.devices.length).toEqual(1);
            expect(parsed.devices[0].id).toEqual("inverter-1");
        });
    });

    describe("#importFromJson", () => {
        it("should import a valid plant design", () => {
            const validJson = JSON.stringify({
                name: "Imported",
                description: "Desc",
                devices: [],
                connections: [],
                createdAt: "2026-01-01T00:00:00.000Z",
                updatedAt: "2026-01-01T00:00:00.000Z",
            });
            const result = service.importFromJson(validJson);
            expect(result).toBeTrue();
            const design = service.getDesign();
            expect(design.name).toEqual("Imported");
            expect(design.description).toEqual("Desc");
        });

        it("should return false for invalid JSON", () => {
            expect(service.importFromJson("not json")).toBeFalse();
        });

        it("should return false for null/empty input", () => {
            expect(service.importFromJson(null as unknown as string)).toBeFalse();
            expect(service.importFromJson("")).toBeFalse();
        });

        it("should return false for missing required fields", () => {
            const invalidJson = JSON.stringify({ name: "No devices array" });
            expect(service.importFromJson(invalidJson)).toBeFalse();
        });
    });

    describe("#downloadJson", () => {
        it("should create a download link and click it", () => {
            // A real anchor element is required: document.body.appendChild rejects mock objects
            const anchor = document.createElement("a");
            const clickSpy = spyOn(anchor, "click");
            const createElementSpy = spyOn(document, "createElement").and.callFake((tagName: string) =>
                tagName === "a" ? anchor : document.createElement(tagName),
            );
            const appendChildSpy = spyOn(document.body, "appendChild").and.callThrough();
            const removeChildSpy = spyOn(document.body, "removeChild").and.callThrough();
            const revokeSpy = spyOn(URL, "revokeObjectURL");
            spyOn(URL, "createObjectURL").and.returnValue("blob:url");

            service.downloadJson("test-design");

            expect(createElementSpy).toHaveBeenCalledWith("a");
            expect(anchor.download).toEqual("test-design.json");
            expect(clickSpy).toHaveBeenCalled();
            expect(appendChildSpy).toHaveBeenCalledWith(anchor);
            expect(removeChildSpy).toHaveBeenCalledWith(anchor);
            expect(revokeSpy).toHaveBeenCalledWith("blob:url");
        });
    });

    describe("#setDeployStatus", () => {
        beforeEach(() => {
            service.addDevice(DeviceType.BATTERY, 0, 0);
        });

        it("should set the deploy status and error for a device", () => {
            service.setDeployStatus("battery-1", "failed", "Something went wrong");
            const device = service.getDesign().devices[0];
            expect(device.deployStatus).toEqual("failed");
            expect(device.deployError).toEqual("Something went wrong");
        });

        it("should clear the error when status is not failed", () => {
            service.setDeployStatus("battery-1", "failed", "Something went wrong");
            service.setDeployStatus("battery-1", "success");
            const device = service.getDesign().devices[0];
            expect(device.deployStatus).toEqual("success");
            expect(device.deployError).toBeNull();
        });

        it("should not throw when setting status on a non-existent device", () => {
            expect(() => service.setDeployStatus("non-existent", "success")).not.toThrow();
        });

        it("should update updatedAt", () => {
            const before = service.getDesign().updatedAt;
            service.setDeployStatus("battery-1", "success");
            const after = service.getDesign().updatedAt;
            expect(after >= before).toBeTrue();
        });
    });

    describe("#setComponentId", () => {
        beforeEach(() => {
            service.addDevice(DeviceType.BATTERY, 0, 0);
        });

        it("should set the component id for a device", () => {
            service.setComponentId("battery-1", "ess0");
            const device = service.getDesign().devices[0];
            expect(device.componentId).toEqual("ess0");
        });

        it("should update updatedAt", () => {
            const before = service.getDesign().updatedAt;
            service.setComponentId("battery-1", "ess0");
            const after = service.getDesign().updatedAt;
            expect(after >= before).toBeTrue();
        });
    });

    describe("#setAllDeployStatus", () => {
        beforeEach(() => {
            service.addDevice(DeviceType.BATTERY, 0, 0);
            service.addDevice(DeviceType.POI, 100, 100);
        });

        it("should set the deploy status for all devices", () => {
            service.setAllDeployStatus("deploying");
            const design = service.getDesign();
            expect(design.devices[0].deployStatus).toEqual("deploying");
            expect(design.devices[1].deployStatus).toEqual("deploying");
            expect(design.devices[0].deployError).toBeNull();
            expect(design.devices[1].deployError).toBeNull();
        });

        it("should set the given error for all devices", () => {
            service.setAllDeployStatus("failed", "Deployment failed and was rolled back.");
            const design = service.getDesign();
            expect(design.devices[0].deployError).toEqual("Deployment failed and was rolled back.");
            expect(design.devices[1].deployError).toEqual("Deployment failed and was rolled back.");
        });

        it("should update updatedAt", () => {
            const before = service.getDesign().updatedAt;
            service.setAllDeployStatus("success");
            const after = service.getDesign().updatedAt;
            expect(after >= before).toBeTrue();
        });
    });
});
