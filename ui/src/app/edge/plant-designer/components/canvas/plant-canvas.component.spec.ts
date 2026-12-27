import { LOCALE_ID, signal, WritableSignal } from "@angular/core";
import { ComponentFixture, TestBed } from "@angular/core/testing";
import { By } from "@angular/platform-browser";
import { AlertController, AlertOptions } from "@ionic/angular";
import { provideTranslateLoader, provideTranslateService, TranslateService } from "@ngx-translate/core";
import { Edge } from "src/app/shared/components/edge/edge";
import { DummyConfig } from "src/app/shared/components/edge/edgeconfig.spec";
import { JsonrpcRequest, JsonrpcResponseSuccess } from "src/app/shared/jsonrpc/base";
import { CreateComponentConfigRequest } from "src/app/shared/jsonrpc/request/createComponentConfigRequest";
import { DeleteComponentConfigRequest } from "src/app/shared/jsonrpc/request/deleteComponentConfigRequest";
import { Service } from "src/app/shared/service/service";
import { Websocket } from "src/app/shared/service/websocket";
import { Language, MyTranslateLoader } from "src/app/shared/type/language";
import { Role } from "src/app/shared/type/role";
import { PlantDesign, PlantDevice, DeviceType, createConnection, createDevice, createEmptyPlantDesign, } from "../../models/plant-design";
import { DeployEntry, EdgeDeployService } from "../../services/edge-deploy-service";
import { PlantDesignService } from "../../services/plant-design-service";
import { PlantCanvasComponent } from "./plant-canvas.component";

const SUCCESS_RESPONSE: JsonrpcResponseSuccess = { id: "test-response", jsonrpc: "2.0", result: {} };

interface AlertDismissResult {
    role?: string;
    data?: unknown;
}

interface AlertMock {
    present(): Promise<void>;
    onDidDismiss(): Promise<AlertDismissResult>;
}

interface AlertControllerMock {
    create(options: AlertOptions): Promise<AlertMock>;
}

function createTestDesign(): PlantDesign {
    return {
        ...createEmptyPlantDesign("Test Plant"),
        devices: [
            createDevice("battery-1", DeviceType.BATTERY, 100, 100),
            createDevice("poi-1", DeviceType.POI, 400, 100),
        ],
    };
}

/** Simulates a change event from a text input. */
function createChangeEvent(value: string): Event {
    const event = new Event("change");
    Object.defineProperty(event, "target", { get: () => ({ value }) });
    return event;
}

/** Simulates a mouseup on a device node or on empty canvas space. */
function createMouseUpEvent(target: SVGElement | HTMLElement): MouseEvent {
    const event = new MouseEvent("mouseup");
    Object.defineProperty(event, "currentTarget", { value: target });
    return event;
}

function svgGroupFor(deviceId: string): SVGElement {
    const group = document.createElementNS("http://www.w3.org/2000/svg", "g");
    group.setAttribute("data-device-id", deviceId);
    return group;
}

describe("PlantCanvasComponent", () => {
    let component: PlantCanvasComponent;
    let fixture: ComponentFixture<PlantCanvasComponent>;
    let translate: TranslateService;

    let designSignal: WritableSignal<PlantDesign>;
    let currentEdgeSignal: WritableSignal<Edge | null>;
    let mockDesignService: jasmine.SpyObj<PlantDesignService>;
    let mockDeployService: jasmine.SpyObj<EdgeDeployService>;
    let mockWebsocket: jasmine.SpyObj<Websocket>;
    let mockService: jasmine.SpyObj<Service>;
    let mockAlert: jasmine.SpyObj<AlertMock>;
    let mockAlertController: jasmine.SpyObj<AlertControllerMock>;

    beforeEach(async () => {
        designSignal = signal<PlantDesign>(createTestDesign());
        mockDesignService = jasmine.createSpyObj<PlantDesignService>(
            "PlantDesignService",
            [
                "getDesign",
                "setDesign",
                "newDesign",
                "addDevice",
                "removeDevice",
                "updateDevice",
                "addConnection",
                "removeConnection",
                "updateDesignMeta",
                "updateConnectionLabel",
                "exportToJson",
                "importFromJson",
                "downloadJson",
                "setDeployStatus",
                "setComponentId",
                "setAllDeployStatus",
            ],
            { design: designSignal },
        );

        mockDeployService = jasmine.createSpyObj<EdgeDeployService>("EdgeDeployService", [
            "deployRequests",
            "rollbackRequests",
            "deleteRequest",
        ]);
        mockDeployService.deployRequests.and.returnValue({
            entries: [],
            deviceComponentIds: new Map<string, string>(),
        });

        mockWebsocket = jasmine.createSpyObj<Websocket>("Websocket", ["sendRequest"]);
        mockWebsocket.sendRequest.and.resolveTo(SUCCESS_RESPONSE);

        currentEdgeSignal = signal<Edge | null>(DummyConfig.dummyEdge({ role: Role.ADMIN }));
        mockService = jasmine.createSpyObj<Service>("Service", ["toast"], { currentEdge: currentEdgeSignal });
        mockService.toast.and.resolveTo(undefined);

        mockAlert = jasmine.createSpyObj<AlertMock>("Alert", ["present", "onDidDismiss"]);
        mockAlert.present.and.resolveTo(undefined);
        mockAlert.onDidDismiss.and.resolveTo({ role: "cancel" });
        mockAlertController = jasmine.createSpyObj<AlertControllerMock>("AlertController", ["create"]);
        mockAlertController.create.and.resolveTo(mockAlert);

        await TestBed.configureTestingModule({
            imports: [PlantCanvasComponent],
            providers: [
                provideTranslateService({
                    loader: provideTranslateLoader(MyTranslateLoader),
                    fallbackLang: Language.DEFAULT.key,
                }),
                TranslateService,
                { provide: LOCALE_ID, useValue: Language.DEFAULT.key },
                { provide: PlantDesignService, useValue: mockDesignService },
                { provide: EdgeDeployService, useValue: mockDeployService },
                { provide: Websocket, useValue: mockWebsocket },
                { provide: Service, useValue: mockService },
                { provide: AlertController, useValue: mockAlertController },
            ],
        })
            .compileComponents()
            .then(() => {
                translate = TestBed.inject(TranslateService);
                void translate.use(Language.DEFAULT.key);
                fixture = TestBed.createComponent(PlantCanvasComponent);
                component = fixture.componentInstance;
            });
    });

    it("should create", () => {
        expect(component).toBeTruthy();
    });

    describe("#design", () => {
        it("should initialize from the design service signal", () => {
            expect(component.design().name).toEqual("Test Plant");
            expect(component.design().devices.length).toEqual(2);
        });

        it("should refresh when the service design changes", () => {
            designSignal.set({ ...createTestDesign(), name: "Updated" });
            expect(component.design().name).toEqual("Updated");
        });
    });

    it("should disable the deploy button when there are no devices", () => {
        designSignal.set(createEmptyPlantDesign("Empty"));
        fixture.detectChanges();
        const deployButton = fixture.debugElement.query(By.css('ion-button[color="primary"]'));
        expect(deployButton?.nativeElement.disabled).toBe(true);
    });

    describe("#onAddDevice", () => {
        it("should delegate to the design service with a default position", () => {
            designSignal.set(createEmptyPlantDesign("Empty"));
            component.onAddDevice(DeviceType.BATTERY);
            expect(mockDesignService.addDevice).toHaveBeenCalledWith(DeviceType.BATTERY, 100, 100);
        });

        it("should offset the position for each existing device", () => {
            designSignal.set({
                ...createTestDesign(),
                devices: [
                    createDevice("meter-1", DeviceType.METER, 0, 0),
                    createDevice("meter-2", DeviceType.METER, 0, 0),
                ],
            });
            component.onAddDevice(DeviceType.BATTERY);
            expect(mockDesignService.addDevice).toHaveBeenCalledWith(DeviceType.BATTERY, 160, 160);
        });
    });

    describe("#onDeleteDevice", () => {
        it("should remove the device and clear selection if it was selected", async () => {
            mockAlert.onDidDismiss.and.resolveTo({ role: "destructive" });
            component.selectedDeviceId.set("battery-1");
            await component.onDeleteDevice("battery-1");
            expect(mockDesignService.removeDevice).toHaveBeenCalledWith("battery-1");
            expect(component.selectedDeviceId()).toBeNull();
        });

        it("should keep the selection when the confirmation is cancelled", async () => {
            mockAlert.onDidDismiss.and.resolveTo({ role: "cancel" });
            component.selectedDeviceId.set("battery-1");
            await component.onDeleteDevice("battery-1");
            expect(mockDesignService.removeDevice).not.toHaveBeenCalled();
            expect(component.selectedDeviceId()).toEqual("battery-1");
        });

        it("should not clear selection if a different device is selected", async () => {
            mockAlert.onDidDismiss.and.resolveTo({ role: "destructive" });
            component.selectedDeviceId.set("poi-1");
            await component.onDeleteDevice("battery-1");
            expect(component.selectedDeviceId()).toEqual("poi-1");
        });
    });

    describe("#onDeviceClick / #onCanvasClick", () => {
        it("should set the selected device and stop propagation", () => {
            const event = new MouseEvent("click");
            spyOn(event, "stopPropagation");
            component.onDeviceClick("battery-1", event);
            expect(component.selectedDeviceId()).toEqual("battery-1");
            expect(event.stopPropagation).toHaveBeenCalled();
        });

        it("should clear the selected device", () => {
            component.selectedDeviceId.set("battery-1");
            component.onCanvasClick();
            expect(component.selectedDeviceId()).toBeNull();
        });

        it("should close an open context menu", () => {
            component.contextMenuPosition.set({ x: 10, y: 10 });
            component.contextMenuTarget.set("battery-1");
            component.onCanvasClick();
            expect(component.contextMenuPosition()).toBeNull();
            expect(component.contextMenuTarget()).toBeNull();
        });
    });

    describe("#selectAll / #selectNone / #isDeviceMultiSelected", () => {
        it("should select all devices", () => {
            component.selectAll();
            expect(component.selectedDeviceIds().size).toEqual(2);
            expect(component.selectedDeviceIds().has("battery-1")).toBeTrue();
            expect(component.selectedDeviceIds().has("poi-1")).toBeTrue();
            expect(component.selectedDeviceId()).toEqual("battery-1");
            expect(component.isDeviceMultiSelected("battery-1")).toBeTrue();
            expect(component.isDeviceMultiSelected("poi-1")).toBeTrue();
        });

        it("should select none", () => {
            component.selectAll();
            component.selectNone();
            expect(component.selectedDeviceIds().size).toEqual(0);
            expect(component.selectedDeviceId()).toBeNull();
            expect(component.isDeviceMultiSelected("battery-1")).toBeFalse();
        });

        it("should select none when there are no devices", () => {
            designSignal.set(createEmptyPlantDesign("Empty"));
            component.selectAll();
            expect(component.selectedDeviceIds().size).toEqual(0);
            expect(component.selectedDeviceId()).toBeNull();
        });
    });

    describe("#onStartConnection / #onDeviceMouseUp", () => {
        it("should add a connection when the mouse is released over another device", () => {
            component.onStartConnection("battery-1");
            component.onDeviceMouseUp(createMouseUpEvent(svgGroupFor("poi-1")));
            expect(mockDesignService.addConnection).toHaveBeenCalledWith("battery-1", "poi-1");
        });

        it("should not add a connection when the mouse is released over the source device", () => {
            component.onStartConnection("battery-1");
            component.onDeviceMouseUp(createMouseUpEvent(svgGroupFor("battery-1")));
            expect(mockDesignService.addConnection).not.toHaveBeenCalled();
        });

        it("should cancel the connection when the mouse is released on empty canvas space", () => {
            component.onStartConnection("battery-1");
            component.onDeviceMouseUp(createMouseUpEvent(document.createElement("div")));
            expect(mockDesignService.addConnection).not.toHaveBeenCalled();
        });

        it("should not add a duplicate connection", () => {
            designSignal.set({
                ...createTestDesign(),
                connections: [createConnection("conn-1", "battery-1", "poi-1", "")],
            });
            component.onStartConnection("battery-1");
            component.onDeviceMouseUp(createMouseUpEvent(svgGroupFor("poi-1")));
            expect(mockDesignService.addConnection).not.toHaveBeenCalled();
        });

        it("should cancel an in-progress connection on Escape", () => {
            component.onStartConnection("battery-1");
            component.onKeydown(new KeyboardEvent("keydown", { key: "Escape" }));
            component.onCompleteConnection("poi-1");
            expect(mockDesignService.addConnection).not.toHaveBeenCalled();
        });
    });

    describe("#onCompleteConnection", () => {
        it("should not add a connection to the same device", () => {
            component.onStartConnection("battery-1");
            component.onCompleteConnection("battery-1");
            expect(mockDesignService.addConnection).not.toHaveBeenCalled();
        });
    });

    describe("#onDeleteConnection", () => {
        it("should delegate to the design service", () => {
            component.onDeleteConnection("conn-1");
            expect(mockDesignService.removeConnection).toHaveBeenCalledWith("conn-1");
        });
    });

    describe("#onEditConnectionLabel", () => {
        it("should update the connection label on confirm", async () => {
            mockAlert.onDidDismiss.and.resolveTo({ role: "confirm", data: { values: { label: "Main busbar" } } });
            await component.onEditConnectionLabel("conn-1", new MouseEvent("click"));
            expect(mockDesignService.updateConnectionLabel).toHaveBeenCalledWith("conn-1", "Main busbar");
        });

        it("should not update the connection label on cancel", async () => {
            mockAlert.onDidDismiss.and.resolveTo({ role: "cancel" });
            await component.onEditConnectionLabel("conn-1", new MouseEvent("click"));
            expect(mockDesignService.updateConnectionLabel).not.toHaveBeenCalled();
        });
    });

    describe("#onVendorChange / #onModelChange", () => {
        it("should update the vendor via the design service", () => {
            component.onVendorChange("battery-1", "ACME");
            expect(mockDesignService.updateDevice).toHaveBeenCalledWith("battery-1", { vendor: "ACME" });
        });

        it("should update the model via the design service", () => {
            component.onModelChange("battery-1", "Bat 3000");
            expect(mockDesignService.updateDevice).toHaveBeenCalledWith("battery-1", { model: "Bat 3000" });
        });
    });

    describe("#onPropertyChange", () => {
        it("should record a translated error for an invalid numeric property", () => {
            component.onPropertyChange("battery-1", "capacity", createChangeEvent("not-a-number"));
            expect(component.getPropertyError("battery-1", "capacity")).toEqual("Please enter a valid number");
            expect(mockDesignService.updateDevice).not.toHaveBeenCalled();
        });

        it("should store a valid numeric property as a number", () => {
            component.onPropertyChange("battery-1", "capacity", createChangeEvent("5000"));
            expect(mockDesignService.updateDevice).toHaveBeenCalledWith("battery-1", {
                properties: { capacity: 5000, maxPower: 10000 },
            });
            expect(component.getPropertyError("battery-1", "capacity")).toBeNull();
        });

        it("should allow clearing a numeric property", () => {
            component.onPropertyChange("battery-1", "capacity", createChangeEvent(""));
            expect(mockDesignService.updateDevice).toHaveBeenCalledWith("battery-1", {
                properties: { capacity: "", maxPower: 10000 },
            });
            expect(component.getPropertyError("battery-1", "capacity")).toBeNull();
        });

        it("should keep non-numeric properties as strings", () => {
            component.onPropertyChange("battery-1", "vendor", createChangeEvent("ACME"));
            expect(mockDesignService.updateDevice).toHaveBeenCalledWith("battery-1", {
                properties: { vendor: "ACME", capacity: 10000, maxPower: 10000 },
            });
        });
    });

    describe("#onKeydown", () => {
        it("should clear the selection on Escape", () => {
            component.selectedDeviceId.set("battery-1");
            component.selectedDeviceIds.set(new Set<string>(["battery-1"]));
            component.contextMenuPosition.set({ x: 10, y: 10 });
            component.onKeydown(new KeyboardEvent("keydown", { key: "Escape" }));
            expect(component.selectedDeviceId()).toBeNull();
            expect(component.selectedDeviceIds().size).toEqual(0);
            expect(component.contextMenuPosition()).toBeNull();
        });

        it("should delete the selected device on Delete key", () => {
            spyOn(component, "onDeleteDevice").and.resolveTo(undefined);
            component.selectedDeviceId.set("battery-1");
            component.onKeydown(new KeyboardEvent("keydown", { key: "Delete" }));
            expect(component.onDeleteDevice).toHaveBeenCalledWith("battery-1");
        });

        it("should delete the selected device on Backspace key", () => {
            spyOn(component, "onDeleteDevice").and.resolveTo(undefined);
            component.selectedDeviceId.set("battery-1");
            component.onKeydown(new KeyboardEvent("keydown", { key: "Backspace" }));
            expect(component.onDeleteDevice).toHaveBeenCalledWith("battery-1");
        });

        it("should not delete a device when the key was pressed inside an input field", () => {
            spyOn(component, "onDeleteDevice");
            const input = document.createElement("input");
            const event = new KeyboardEvent("keydown", { key: "Backspace" });
            Object.defineProperty(event, "target", { value: input });
            component.selectedDeviceId.set("battery-1");
            component.onKeydown(event);
            expect(component.onDeleteDevice).not.toHaveBeenCalled();
        });

        it("should do nothing on a non-shortcut key", () => {
            spyOn(component, "onDeleteDevice");
            component.selectedDeviceId.set("battery-1");
            component.onKeydown(new KeyboardEvent("keydown", { key: "Enter" }));
            expect(component.onDeleteDevice).not.toHaveBeenCalled();
        });
    });

    describe("#deployToEdge", () => {
        const entryFor = (componentId: string): DeployEntry => ({
            request: new CreateComponentConfigRequest({
                factoryPid: "Simulator.EssSymmetric.Reacting",
                properties: [{ name: "id", value: componentId }],
            }),
            componentId,
        });

        it("should show an error toast when no edge is selected", async () => {
            currentEdgeSignal.set(null);
            await component.deployToEdge();
            expect(mockWebsocket.sendRequest).not.toHaveBeenCalled();
            expect(mockService.toast).toHaveBeenCalledWith("No Edge selected. Please select an Edge first.", "danger");
        });

        it("should show an error toast when the design has an unresolved device reference", async () => {
            mockDeployService.deployRequests.and.throwError(new Error("unresolved reference"));
            await component.deployToEdge();
            expect(mockWebsocket.sendRequest).not.toHaveBeenCalled();
            expect(mockService.toast).toHaveBeenCalledWith(
                "The plant design cannot be deployed: a device reference could not be resolved.",
                "danger",
            );
        });

        it("should show a connection error toast when the design has an invalid energy-flow connection", async () => {
            mockDeployService.deployRequests.and.throwError(
                new Error('Connection "battery-1" → "poi-1" is not a valid energy-flow connection'),
            );
            await component.deployToEdge();
            expect(mockWebsocket.sendRequest).not.toHaveBeenCalled();
            expect(mockService.toast).toHaveBeenCalledWith(
                "The plant design cannot be deployed: a connection is not a valid energy-flow connection.",
                "danger",
            );
        });

        it("should show an offline toast when the Edge is offline", async () => {
            currentEdgeSignal.set(DummyConfig.dummyEdge({ role: Role.ADMIN, isOnline: false }));
            await component.deployToEdge();
            expect(mockWebsocket.sendRequest).not.toHaveBeenCalled();
            expect(mockService.toast).toHaveBeenCalledWith("Edge appears offline. Please reconnect first.", "danger");
        });

        it("should clear stale component ids when an Edge component no longer exists (Edge restarted)", async () => {
            designSignal.set({
                ...createTestDesign(),
                devices: [{ ...createTestDesign().devices[0], componentId: "ess0" }],
            });
            let sendRequestCalls = 0;
            mockWebsocket.sendRequest.and.callFake(<T extends JsonrpcResponseSuccess>(
                request: JsonrpcRequest,
            ): Promise<T> => {
                sendRequestCalls++;
                if (sendRequestCalls === 1) {
                    // First call is edge.getChannels (stale component check) — component no longer exists
                    return Promise.reject<T>(new Error("network error"));
                }
                return Promise.resolve(SUCCESS_RESPONSE as unknown as T);
            });
            mockDeployService.deployRequests.and.returnValue({
                entries: [],
                deviceComponentIds: new Map<string, string>(),
            });

            await component.deployToEdge();

            expect(mockDesignService.setComponentId).toHaveBeenCalledWith("battery-1", null);
            expect(mockDesignService.setDeployStatus).toHaveBeenCalledWith("battery-1", "idle");
            // No deploy entries → no component-config RPCs sent, only the stale-component check
            expect(mockWebsocket.sendRequest).toHaveBeenCalledTimes(1);
            expect(component.isDeploying()).toBeFalse();
        });

        it("should send deploy requests, store component ids and show a success toast", async () => {
            const batteryEntry = entryFor("ess0");
            mockDeployService.deployRequests.and.returnValue({
                entries: [batteryEntry],
                deviceComponentIds: new Map<string, string>([["battery-1", "ess0"]]),
            });

            await component.deployToEdge();

            expect(mockDesignService.setAllDeployStatus).toHaveBeenCalledWith("deploying");
            expect(mockWebsocket.sendRequest).toHaveBeenCalledWith(batteryEntry.request);
            expect(mockDesignService.setComponentId).toHaveBeenCalledWith("battery-1", "ess0");
            expect(mockDesignService.setDeployStatus).toHaveBeenCalledWith("battery-1", "success");
            expect(mockDesignService.setDeployStatus).toHaveBeenCalledWith("poi-1", "idle");
            expect(mockService.toast).toHaveBeenCalledWith(
                'Plant design deployed to Edge "edge0" (1 component(s)).',
                "success",
            );
            expect(component.isDeploying()).toBeFalse();
        });

        it("should rollback created components when a deploy request fails", async () => {
            const batteryEntry = entryFor("ess0");
            const poiEntry = entryFor("meter0");
            mockDeployService.deployRequests.and.returnValue({
                entries: [batteryEntry, poiEntry],
                deviceComponentIds: new Map<string, string>([["battery-1", "ess0"]]),
            });
            const rollbackRequest = new DeleteComponentConfigRequest({ componentId: "ess0" });
            mockDeployService.rollbackRequests.and.returnValue([rollbackRequest]);
            mockWebsocket.sendRequest.and.callFake(
                <T extends JsonrpcResponseSuccess>(request: JsonrpcRequest): Promise<T> =>
                    request === poiEntry.request
                        ? Promise.reject<T>(new Error("network error"))
                        : (Promise.resolve(SUCCESS_RESPONSE) as Promise<T>),
            );

            await component.deployToEdge();

            expect(mockDeployService.rollbackRequests).toHaveBeenCalledWith(["ess0"]);
            expect(mockWebsocket.sendRequest).toHaveBeenCalledWith(rollbackRequest);
            expect(mockDesignService.setAllDeployStatus).toHaveBeenCalledWith(
                "failed",
                "Deployment failed and was rolled back.",
            );
            expect(mockService.toast).toHaveBeenCalledWith("Failed to deploy plant design.", "danger");
            expect(component.isDeploying()).toBeFalse();
        });

        it("should report an incomplete rollback when deleting created components fails", async () => {
            const batteryEntry = entryFor("ess0");
            mockDeployService.deployRequests.and.returnValue({
                entries: [batteryEntry],
                deviceComponentIds: new Map<string, string>([["battery-1", "ess0"]]),
            });
            mockDeployService.rollbackRequests.and.returnValue([
                new DeleteComponentConfigRequest({ componentId: "ess0" }),
            ]);
            mockWebsocket.sendRequest.and.rejectWith(new Error("network error"));

            await component.deployToEdge();

            expect(mockDesignService.setAllDeployStatus).toHaveBeenCalledWith(
                "failed",
                "Deployment failed. Rollback incomplete: some components could not be deleted.",
            );
            expect(mockService.toast).toHaveBeenCalledWith("Failed to deploy plant design.", "danger");
        });
    });

    describe("#getDeviceDeployStatus / #getDeviceDeployError", () => {
        beforeEach(() => {
            const battery: PlantDevice = {
                ...createDevice("battery-1", DeviceType.BATTERY, 100, 100),
                deployStatus: "failed",
                deployError: "boom",
            };
            const poi: PlantDevice = {
                ...createDevice("poi-1", DeviceType.POI, 400, 100),
                deployStatus: "success",
            };
            designSignal.set({ ...createTestDesign(), devices: [battery, poi] });
        });

        it("should return the deploy status for a device", () => {
            expect(component.getDeviceDeployStatus("battery-1")).toEqual("failed");
            expect(component.getDeviceDeployStatus("poi-1")).toEqual("success");
            expect(component.getDeviceDeployStatus("unknown")).toEqual("idle");
        });

        it("should return the deploy error for a device", () => {
            expect(component.getDeviceDeployError("battery-1")).toEqual("boom");
            expect(component.getDeviceDeployError("poi-1")).toBeNull();
            expect(component.getDeviceDeployError("unknown")).toBeNull();
        });
    });

    describe("context menu", () => {
        it("should open and close the context menu", async () => {
            await component.onContextMenu(new MouseEvent("contextmenu"), "battery-1");
            expect(component.contextMenuPosition()).not.toBeNull();
            expect(component.contextMenuTarget()).toEqual("battery-1");

            component.closeContextMenu();
            expect(component.contextMenuPosition()).toBeNull();
            expect(component.contextMenuTarget()).toBeNull();
        });

        it("should delete the targeted device from the context menu", async () => {
            mockAlert.onDidDismiss.and.resolveTo({ role: "destructive" });
            await component.onContextMenuDelete("battery-1");
            expect(component.contextMenuPosition()).toBeNull();
            expect(mockDesignService.removeDevice).toHaveBeenCalledWith("battery-1");
        });

        it("should select all from the context menu", () => {
            spyOn(component, "selectAll");
            component.onContextMenuSelectAll();
            expect(component.contextMenuPosition()).toBeNull();
            expect(component.selectAll).toHaveBeenCalled();
        });

        it("should select none from the context menu", () => {
            spyOn(component, "selectNone");
            component.onContextMenuSelectNone();
            expect(component.contextMenuPosition()).toBeNull();
            expect(component.selectNone).toHaveBeenCalled();
        });
    });

    describe("#connectionsWithPoints / #getConnectionSource", () => {
        it("should compute connection line endpoints from the device centers", () => {
            designSignal.set({
                ...createTestDesign(),
                connections: [createConnection("conn-1", "battery-1", "poi-1", "")],
            });
            const [conn] = component.connectionsWithPoints;
            expect(conn.x1).toEqual(160);
            expect(conn.y1).toEqual(140);
            expect(conn.x2).toEqual(460);
            expect(conn.y2).toEqual(140);
        });

        it("should fall back to 0/0 for connections to missing devices", () => {
            designSignal.set({
                ...createTestDesign(),
                connections: [createConnection("conn-1", "battery-1", "unknown", "")],
            });
            const [conn] = component.connectionsWithPoints;
            expect(conn.x2).toEqual(0);
            expect(conn.y2).toEqual(0);
        });

        it("should return 0 when no connection source device is set", () => {
            expect(component.getConnectionSourceX()).toEqual(0);
            expect(component.getConnectionSourceY()).toEqual(0);
        });

        it("should return the center of the connection source device", () => {
            component.onStartConnection("battery-1");
            expect(component.getConnectionSourceX()).toEqual(160);
            expect(component.getConnectionSourceY()).toEqual(140);
        });
    });
});
