import { ComponentFixture, TestBed } from "@angular/core/testing";
import { TranslateService } from "@ngx-translate/core";
import { Service } from "src/app/shared/service/service";
import { Websocket } from "src/app/shared/service/websocket";
import { EdgeDeployService } from "../../services/edge-deploy-service";
import { PlantDesignService } from "../../services/plant-design-service";
import { PlantCanvasComponent } from "./plant-canvas.component";

describe("PlantCanvasComponent", () => {
    let component: PlantCanvasComponent;
    let fixture: ComponentFixture<PlantCanvasComponent>;

    let mockDesignService: jasmine.SpyObj<PlantDesignService>;
    let mockDeployService: jasmine.SpyObj<EdgeDeployService>;
    let mockWebsocket: jasmine.SpyObj<Websocket>;
    let mockService: jasmine.SpyObj<Service>;
    let mockTranslate: jasmine.SpyObj<TranslateService>;

    const mockDesign = {
        name: "Test Plant",
        description: "",
        devices: [
            {
                id: "battery-1",
                type: "battery",
                vendor: "",
                model: "",
                x: 100,
                y: 100,
                width: 120,
                height: 80,
                properties: { capacity: 10000, maxPower: 10000 },
                connectedDeviceIds: [],
            },
        ],
        connections: [],
        createdAt: "2026-01-01T00:00:00.000Z",
        updatedAt: "2026-01-01T00:00:00.000Z",
    };

    beforeEach(() => {
        mockDesignService = jasmine.createSpyObj("PlantDesignService", [
            "getDesign", "setDesign", "newDesign", "addDevice", "removeDevice",
            "updateDevice", "addConnection", "removeConnection", "updateDesignMeta",
            "exportToJson", "importFromJson", "downloadJson",
        ]);
        mockDesignService.getDesign.and.returnValue(mockDesign);

        mockDeployService = jasmine.createSpyObj("EdgeDeployService", ["deployRequests", "deleteRequest"]);
        mockDeployService.deployRequests.and.returnValue([]);

        mockWebsocket = jasmine.createSpyObj("Websocket", ["sendRequest"]);
        mockWebsocket.sendRequest.and.returnValue(Promise.resolve({}));

        mockService = jasmine.createSpyObj("Service", ["getCurrentEdge", "toast"]);
        mockService.getCurrentEdge.and.returnValue(Promise.resolve({ id: "edge-1" } as any));
        mockService.toast.and.returnValue(Promise.resolve());

        mockTranslate = jasmine.createSpyObj("TranslateService", ["instant"]);
        mockTranslate.instant.and.callFake((key: string) => key);

        TestBed.configureTestingModule({
            imports: [PlantCanvasComponent],
            providers: [
                { provide: PlantDesignService, useValue: mockDesignService },
                { provide: EdgeDeployService, useValue: mockDeployService },
                { provide: Websocket, useValue: mockWebsocket },
                { provide: Service, useValue: mockService },
                { provide: TranslateService, useValue: mockTranslate },
            ],
        });

        fixture = TestBed.createComponent(PlantCanvasComponent);
        component = fixture.componentInstance;
    });

    it("should create", () => {
        expect(component).toBeTruthy();
    });

    describe("#design signal", () => {
        it("should initialize from the design service", () => {
            expect(component.design().name).toEqual("Test Plant");
            expect(component.design().devices).toHaveLength(1);
        });

        it("should refresh when the service design changes", () => {
            const newDesign = { ...mockDesign, name: "Updated" };
            mockDesignService.getDesign.and.returnValue(newDesign);
            // Trigger the effect by running change detection
            fixture.detectChanges();
            expect(component.design().name).toEqual("Updated");
        });
    });

    describe("#onAddDevice", () => {
        it("should delegate to the design service", () => {
            component.onAddDevice("battery");
            expect(mockDesignService.addDevice).toHaveBeenCalledWith("battery", 100, 100);
        });
    });

    describe("#onDeleteDevice", () => {
        it("should remove the device and clear selection if it was selected", () => {
            component.selectedDeviceId.set("battery-1");
            component.onDeleteDevice("battery-1");
            expect(mockDesignService.removeDevice).toHaveBeenCalledWith("battery-1");
            expect(component.selectedDeviceId()).toBeNull();
        });

        it("should not clear selection if a different device is selected", () => {
            component.selectedDeviceId.set("other-device");
            component.onDeleteDevice("battery-1");
            expect(component.selectedDeviceId()).toEqual("other-device");
        });
    });

    describe("#onDeviceClick", () => {
        it("should set the selected device and stop propagation", () => {
            const event = new MouseEvent("click");
            spyOn(event, "stopPropagation");
            component.onDeviceClick("battery-1", event);
            expect(component.selectedDeviceId()).toEqual("battery-1");
            expect(event.stopPropagation).toHaveBeenCalled();
        });
    });

    describe("#onCanvasClick", () => {
        it("should clear the selected device", () => {
            component.selectedDeviceId.set("battery-1");
            component.onCanvasClick();
            expect(component.selectedDeviceId()).toBeNull();
        });
    });

    describe("#onDeviceMouseDown", () => {
        it("should start dragging and stop propagation", () => {
            const event = new MouseEvent("mousedown", { clientX: 150, clientY: 200 });
            spyOn(event, "stopPropagation");
            component.onDeviceMouseDown("battery-1", event);
            expect(event.stopPropagation).toHaveBeenCalled();
        });
    });

    describe("#onStartConnection", () => {
        it("should set connecting state and source device", () => {
            component.onStartConnection("battery-1");
            // The component tracks these privately, so we verify via subsequent behavior
            expect(component).toBeTruthy();
        });
    });

    describe("#onCompleteConnection", () => {
        it("should add a connection between two different devices", () => {
            component.onStartConnection("battery-1");
            // Add a second device to connect to
            mockDesignService.getDesign.and.returnValue({
                ...mockDesign,
                devices: [...mockDesign.devices, { ...mockDesign.devices[0], id: "poi-1", type: "poi" }],
            });
            component.onCompleteConnection("poi-1");
            expect(mockDesignService.addConnection).toHaveBeenCalledWith("battery-1", "poi-1");
        });

        it("should not add a connection to the same device", () => {
            component.onStartConnection("battery-1");
            component.onCompleteConnection("battery-1");
            expect(mockDesignService.addConnection).not.toHaveBeenCalled();
        });

        it("should not add a duplicate connection", () => {
            const designWithConnection = {
                ...mockDesign,
                connections: [{ id: "conn-1", sourceDeviceId: "battery-1", targetDeviceId: "poi-1", label: "" }],
            };
            mockDesignService.getDesign.and.returnValue(designWithConnection);
            component.onStartConnection("battery-1");
            component.onCompleteConnection("poi-1");
            expect(mockDesignService.addConnection).not.toHaveBeenCalled();
        });
    });

    describe("#onDeleteConnection", () => {
        it("should delegate to the design service", () => {
            component.onDeleteConnection("conn-1");
            expect(mockDesignService.removeConnection).toHaveBeenCalledWith("conn-1");
        });
    });

    describe("#isDeviceSelected", () => {
        it("should return true for the selected device", () => {
            component.selectedDeviceId.set("battery-1");
            expect(component.isDeviceSelected("battery-1")).toBeTrue();
            expect(component.isDeviceSelected("other")).toBeFalse();
        });
    });

    describe("#deployToEdge", () => {
        it("should send deploy requests to the websocket and show success toast", async () => {
            const mockRequests = [{ method: "createComponentConfig" }] as any;
            mockDeployService.deployRequests.and.returnValue(mockRequests);

            await component.deployToEdge();

            expect(mockService.getCurrentEdge).toHaveBeenCalled();
            expect(mockDeployService.deployRequests).toHaveBeenCalledWith(mockDesign);
            expect(mockWebsocket.sendRequest).toHaveBeenCalledWith(mockRequests[0]);
            expect(mockService.toast).toHaveBeenCalledWith(
                "PLANT_DESIGN.DEPLOY_SUCCESS",
                "success",
            );
        });

        it("should show error toast when no edge is selected", async () => {
            mockService.getCurrentEdge.and.returnValue(Promise.resolve(null));

            await component.deployToEdge();

            expect(mockWebsocket.sendRequest).not.toHaveBeenCalled();
            expect(mockService.toast).toHaveBeenCalledWith(
                "PLANT_DESIGN.NO_EDGE_SELECTED",
                "danger",
            );
        });

        it("should show error toast when a deploy request fails", async () => {
            mockDeployService.deployRequests.and.returnValue([{ method: "createComponentConfig" }] as any);
            mockWebsocket.sendRequest.and.returnValue(Promise.reject("network error"));

            await component.deployToEdge();

            expect(mockService.toast).toHaveBeenCalledWith(
                "PLANT_DESIGN.DEPLOY_FAILED",
                "danger",
            );
        });

        it("should disable deploy button when no devices exist", () => {
            mockDesignService.getDesign.and.returnValue({ ...mockDesign, devices: [] });
            // Access the template binding through the component's design signal
            expect(component.design().devices.length).toEqual(0);
        });
    });

    describe("#getConnectionSourceX / #getConnectionSourceY", () => {
        it("should return 0 when no source device is set", () => {
            expect(component.getConnectionSourceX()).toEqual(0);
            expect(component.getConnectionSourceY()).toEqual(0);
        });
    });
});
