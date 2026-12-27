import { CommonModule } from "@angular/common";
import { NgModule } from "@angular/core";
import { SharedModule } from "src/app/shared/shared.module";
import { ControllerModbusTcpApiChartComponent } from "./chart/chart";
import { ModbusTcpApiHistoryFlatComponent } from "./flat/flat";
import { ControllerModbusTcpApiOverviewComponent } from "./overview/overview";

@NgModule({
    imports: [
        CommonModule,
        SharedModule,
        ControllerModbusTcpApiChartComponent,
        ModbusTcpApiHistoryFlatComponent,
        ControllerModbusTcpApiOverviewComponent,
    ],
    exports: [
        ControllerModbusTcpApiOverviewComponent,
        ControllerModbusTcpApiChartComponent,
        ModbusTcpApiHistoryFlatComponent,
    ],
})
export class ControllerModbusTcpApi {}
